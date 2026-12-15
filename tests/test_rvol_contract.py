"""RVOL contract 2: the forming-bucket contract (15 Dec 2026, owner's brief; opt-in, contract 1 stays the default).

Contract 1 (the current metric, d3bbbf2) has two behaviours the brief asks to change:
  1. a day's newest bucket counts by the minute whenever it is short, also when its slot has ended or the session is
     over (a historical gap read as a forming candle);
  2. a short bucket's reference takes the previous slot from volumes[slot - 1], which by then already ends with this
     session's own cumulative volume (the current session inside its own reference).
Contract 2 counts by the minute only the forming bucket of the live session (slot still open), leaves every other
short bucket blank, and builds the reference from earlier sessions only. Nothing else changes: OI, volume, VWAP,
candles, points and every whole-bucket RVOL are identical under both contracts. The fuzz test below pins the exact
set of differences."""
from collections import Counter, defaultdict
from datetime import date, datetime, time as clock_time, timedelta
import random
from pathlib import Path
import sys
from unittest import TestCase, mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.connectors.kite import history
from market_pulse.web import day_store, market_view
from market_pulse.web.market_view import INTERVAL, Candle, DashboardData, expected_slots, rvol_reference, slot_end

TODAY = date(2026, 12, 8)   # 25 slots; earlier sessions close at 15:15 (24 slots)
PAST = [date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1),
        date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)]


def bar(slot, minutes=15, volume=1000):
    return Candle(slot, 100.0, 100.0, 101.0, 99.0, volume, None, None if volume is None else 100.0 * volume, minutes, True)


def ist(hour, minute, day=TODAY):
    return datetime.combine(day, clock_time(hour, minute), tzinfo=history.IST)


def run(contract, buckets, days, now, open_slot=True, compact=True):
    data = DashboardData.__new__(DashboardData)
    data.day, data.now, data.slot = TODAY, now, None
    data.include_open_slot, data.compact_history = open_slot, compact
    data.delivery, data.eod = {}, defaultdict(dict)
    data.candles, data.yardsticks, data.intraday, data.points = defaultdict(dict), defaultdict(dict), {}, {}
    data.rolls, data.past_states, data.cycle_start = set(), {}, days[0]
    data.days = days
    with mock.patch.object(market_view, "rvol_contract", return_value=contract):
        data.fill_stock({"symbol": "SBIN", "cash": "NSE:SBIN"}, buckets, [])
    return data


def board(contract, today_bars, now, open_slot=True, past=None):
    buckets = {("NSE:SBIN", d): (past or (lambda d: [bar(s) for s in range(24)]))(d) for d in PAST}
    buckets["NSE:SBIN", TODAY] = today_bars
    return run(contract, buckets, [*PAST, TODAY], now, open_slot).intraday["SBIN", TODAY]


class ContractSwitch(TestCase):
    def test_default_and_unknown_values_are_contract_1(self):
        for config, expected in (({}, 1), ({"rvol_contract": 1}, 1), ({"rvol_contract": 2}, 2),
                                 ({"rvol_contract": "2"}, 1), ({"rvol_contract": True}, 1),
                                 ({"rvol_contract": 2.0}, 1), ({"rvol_contract": 3}, 1)):
            with mock.patch.object(market_view, "rules", return_value=config):
                self.assertEqual(market_view.rvol_contract(), expected, config)

    def test_the_shipped_settings_keep_contract_1(self):
        market_view.rules.cache_clear()
        try:
            self.assertEqual(market_view.rvol_contract(), 1)
        finally:
            market_view.rules.cache_clear()

    def test_day_fingerprints_change_only_when_the_contract_is_not_1(self):
        # contract 1 keeps today's fingerprints (no extra refile); contract 2 can never reuse a day stored as 1
        with mock.patch.object(market_view, "rvol_contract", return_value=1):
            one = day_store.build_parts(ROOT)
        with mock.patch.object(day_store, "settings_digest", return_value="s"), \
                mock.patch.object(market_view, "rvol_contract", return_value=1):
            self.assertEqual(day_store.build_parts(ROOT), [day_store.perf.BUILD, "s"])
        with mock.patch.object(market_view, "rvol_contract", return_value=2):
            two = day_store.build_parts(ROOT)
        self.assertEqual(two[:2], one)
        self.assertEqual(two[2:], ["rvol_contract=2"])


class FormingBucket(TestCase):
    def test_reference_leaves_out_the_current_session(self):
        # earlier sessions 1000 a bucket; today 4000 a bucket, then 10:15-10:30 forming with 5 minutes at 10:20
        today = [bar(0, volume=4000), bar(1, volume=4000), bar(2, volume=4000), bar(3, volume=4000),
                 bar(4, minutes=5, volume=500)]
        one, two = (board(c, today, ist(10, 20)) for c in (1, 2))
        for s in range(4):
            self.assertAlmostEqual(one[s]["rvol"], 400.0)
            self.assertEqual(one[s]["rvol"], two[s]["rvol"])
        # contract 1: the previous slot's reference is the mean of 8 earlier sessions (4000) and today (16000),
        # 5333.33, above the slot's own usual 5000, so the minute share adds nothing: 16500 / 5333.33
        self.assertAlmostEqual(one[4]["rvol"], 100 * 16500 / ((8 * 4000 + 16000) / 9))
        # contract 2: earlier sessions only, 4000 + 1000 x 5 / 15
        self.assertAlmostEqual(two[4]["rvol"], 100 * 16500 / (4000 + 1000 * 5 / 15))
        self.assertEqual({k: v for k, v in one[4].items() if k != "rvol"}, {k: v for k, v in two[4].items() if k != "rvol"})

    def test_uniform_volume_gives_the_same_forming_value(self):
        today = [bar(0), bar(1), bar(2), bar(3), bar(4, minutes=5, volume=500)]
        one, two = (board(c, today, ist(10, 20)) for c in (1, 2))
        self.assertAlmostEqual(two[4]["rvol"], 100 * 4500 / (4000 + 1000 * 5 / 15))
        self.assertAlmostEqual(one[4]["rvol"], two[4]["rvol"])

    def test_today_cannot_move_its_own_reference(self):
        # contract 2: the forming value scales exactly with today's volume (no self-inclusion)
        light = board(2, [bar(0), bar(1), bar(2), bar(3), bar(4, minutes=5, volume=500)], ist(10, 20))
        heavy = board(2, [bar(0, volume=3000), bar(1, volume=3000), bar(2, volume=3000), bar(3, volume=3000),
                          bar(4, minutes=5, volume=1500)], ist(10, 20))
        self.assertAlmostEqual(heavy[4]["rvol"], 3 * light[4]["rvol"])

    def test_reference_helper(self):
        volumes = defaultdict(list, {0: [10] * 5 + [70], 1: [20] * 5})
        self.assertAlmostEqual(rvol_reference(volumes, 1, 5, False), 20.0)                     # mean(10 x5, 70) = 20
        self.assertAlmostEqual(rvol_reference(volumes, 1, 5, False, own=True), 10 + 10 * 5 / 15)
        self.assertEqual(rvol_reference(volumes, 1, 15, False, own=True), 20)                   # whole: unused


class HistoricalGap(TestCase):
    def test_short_bucket_after_its_slot_ended_is_a_gap(self):
        # 10:31: the 10:15-10:30 bucket has 14 minutes (the 10:29 minute never came) and nothing later yet
        today = [bar(0), bar(1), bar(2), bar(3), bar(4, minutes=14, volume=933)]
        one, two = (board(c, today, ist(10, 31)) for c in (1, 2))
        self.assertAlmostEqual(one[4]["rvol"], 100 * 4933 / (4000 + 1000 * 14 / 15))
        self.assertIsNone(two[4]["rvol"])
        self.assertEqual(one[4]["volume"], two[4]["volume"])      # cumulative volume keeps contract 1's rule

    def test_archived_session_with_a_short_final_candle(self):
        # an archived day (no open slot, after the close): its last bucket is short, a gap in the data
        today = [*(bar(s) for s in range(24)), bar(24, minutes=14, volume=933)]
        one, two = (board(c, today, ist(18, 0), open_slot=False) for c in (1, 2))
        self.assertIsNotNone(one[24]["rvol"])
        self.assertIsNone(two[24]["rvol"])
        for s in range(24):
            self.assertEqual(one[s]["rvol"], two[s]["rvol"])

    def test_forming_close_slot_still_counts(self):
        today = [*(bar(s) for s in range(24)), bar(24, minutes=7, volume=700)]
        two = board(2, today, ist(15, 22))
        self.assertAlmostEqual(two[24]["rvol"], 100 * 24700 / 24000)

    def test_recovery_after_a_gap_follows_the_same_rule(self):
        # 09:30 bucket missing today: later scans use the coverage-matched recovery; a short newest bucket gets
        # one only while its slot is open
        today = [bar(0), bar(2), bar(3, minutes=6, volume=400)]
        live = board(2, today, ist(10, 6))
        ended = board(2, today, ist(10, 16))
        self.assertAlmostEqual(live[3]["rvol"], 100 * (1000 + 1000 + 400) / (2000 + 1000 * 6 / 15))
        self.assertIsNone(ended[3]["rvol"])
        self.assertIsNotNone(board(1, today, ist(10, 16))[3]["rvol"])


def random_day(rng, day, last=None):
    slots = expected_slots(day) if last is None else last + 1
    bars = []
    for s in range(slots):
        roll = rng.random()
        if roll < 0.04:
            continue                                                     # missing bucket
        minutes = 15 if roll > 0.10 else rng.randint(1, 14)               # short bucket
        volume = None if rng.random() < 0.02 else max(1, rng.randint(200, 5000) * minutes // 15)
        bars.append(bar(s, minutes, volume))
    if bars and rng.random() < 0.3:                                       # a short final candle
        b = bars[-1]
        bars[-1] = bar(b.slot, rng.randint(1, 14), None if b.volume is None else max(1, b.volume // 2))
    return bars


def sessions(count):
    days, d = [], TODAY - timedelta(days=1)
    while len(days) < count:
        if history.regular_day(d):
            days.append(d)
        d -= timedelta(days=1)
    return sorted(days)


def fuzz(seeds=400):
    """Run both contracts over seeded random histories; classify every scan whose RVOL differs."""
    seen = Counter()
    ratios = []
    for seed in range(seeds):
        rng = random.Random(seed)
        past = sessions(rng.randint(5, 26))
        days = [*past, TODAY]
        minute = rng.randint(555, 945)
        now = ist(minute // 60, minute % 60)
        open_slot = rng.random() < 0.7
        compact = rng.random() < 0.5
        buckets = {("NSE:SBIN", d): random_day(rng, d) for d in past}
        live_last = max(0, (minute - 555) // INTERVAL)
        today = random_day(rng, TODAY, min(live_last, expected_slots(TODAY) - 1))
        if open_slot and today and today[-1].slot == live_last and rng.random() < 0.6:
            b = today[-1]                                                # the forming candle, minute-accurate
            done = max(1, minute - (555 + live_last * INTERVAL))
            today[-1] = bar(b.slot, min(done, 14), None if b.volume is None else max(1, b.volume * done // 15))
        buckets["NSE:SBIN", TODAY] = today
        one = run(1, buckets, days, now, open_slot, compact)
        two = run(2, buckets, days, now, open_slot, compact)
        assert one.candles == two.candles and one.points == two.points and one.eod == two.eod
        for key, snaps in one.intraday.items():
            day = key[1]
            shown = day == TODAY and open_slot
            by_slot = {b.slot: b for b in buckets["NSE:SBIN", day] if shown or slot_end(day, b.slot) <= now}
            for slot, a in snaps.items():
                b = two.intraday[key][slot]
                assert {k: v for k, v in a.items() if k != "rvol"} == {k: v for k, v in b.items() if k != "rvol"}
                seen["scans"] += 1
                seen["with RVOL (contract 1)"] += a["rvol"] is not None
                if a["rvol"] == b["rvol"]:
                    continue
                candle = by_slot[slot]
                in_progress = (shown and candle.minutes < INTERVAL and slot_end(day, slot) > now
                               and slot == max(by_slot))
                if a["rvol"] is not None and b["rvol"] is not None:
                    assert in_progress and slot > 0, (seed, day, slot)
                    seen["forming: reference without today"] += 1
                    ratios.append(b["rvol"] / a["rvol"])
                elif a["rvol"] is not None and in_progress:
                    seen["forming: fewer than 5 earlier sessions without today"] += 1
                elif a["rvol"] is not None:
                    assert not in_progress and candle.minutes < INTERVAL and slot == max(by_slot), (seed, day, slot)
                    seen["short, slot ended: now blank" + (" (today)" if day == TODAY else " (earlier day)")] += 1
                else:
                    raise AssertionError(("contract 2 gave a value where contract 1 had none", seed, day, slot))
    return seen, ratios


class Fuzz(TestCase):
    def test_every_difference_is_one_of_the_two_intended_kinds(self):
        seen, ratios = fuzz()
        print("\nRVOL contract 1 vs 2 over 400 seeded histories:", dict(seen))
        if ratios:
            ratios.sort()
            print(f"  forming value ratio (2 / 1): min {ratios[0]:.4f}, median {ratios[len(ratios) // 2]:.4f}, "
                  f"max {ratios[-1]:.4f}, n {len(ratios)}")
        self.assertGreater(seen["forming: reference without today"], 0)
        self.assertGreater(seen["short, slot ended: now blank (today)"] + seen["short, slot ended: now blank (earlier day)"], 0)


class StoredDataComparison(TestCase):
    """scripts/rvol_trace.py --backup --contracts: the read-only comparison Dot can run on a backup copy."""

    def test_counts_the_two_kinds_of_difference(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import rvol_trace
        heavy = [*(bar(s, volume=4000) for s in range(24)), bar(24, minutes=14, volume=900)]
        buckets = {("NSE:SBIN", d): [bar(s) for s in range(24)] for d in PAST}
        buckets["NSE:SBIN", PAST[-1]] = [*(bar(s) for s in range(23)), bar(23, minutes=12, volume=800)]
        buckets["NSE:SBIN", TODAY] = heavy
        before = market_view.rvol_contract
        with mock.patch("builtins.print"):
            blanked, forming = rvol_trace.contract_differences(buckets, ["NSE:SBIN"], TODAY)
        self.assertEqual(dict(blanked), {"this day": 1, "earlier days": 1})
        # the reference without today is lower when today is heavy: RVOL 2 above RVOL 1 for slot 2 onward
        self.assertEqual(len(forming[5]), 24)
        self.assertTrue(all(r >= 1 for r in forming[5]))
        self.assertGreater(max(forming[5]), 1.01)
        self.assertIs(market_view.rvol_contract, before)      # the switch is put back
