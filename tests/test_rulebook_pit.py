"""Step 2: trading calendar and point-in-time panel (no look-ahead, unknown stays unknown)."""
import math
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np

import rulebook_fixtures as fx
from market_pulse.rulebook import calendar, pit


@unittest.skipIf(fx.duckdb is None, "duckdb not installed")
class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.con = fx.fresh_db()
        self.days = fx.weekdays(date(2026, 1, 5), 10)
        fx.add_sessions(self.con, self.days)

    def test_window_is_exact_or_unknown(self):
        c = calendar.load(self.con, self.days[-1])
        self.assertEqual(c.window(self.days[4], 3), tuple(self.days[2:5]))
        self.assertIsNone(c.window(self.days[1], 3))
        self.assertEqual(c.prior_window(self.days[9], 3), tuple(self.days[6:9]))
        self.assertEqual(c.prior_window(self.days[9], 3, gap=2), tuple(self.days[4:7]))
        with self.assertRaises(KeyError):
            c.index(date(2026, 1, 10))  # a Saturday with no session

    def test_future_sessions_are_never_loaded(self):
        c = calendar.load(self.con, self.days[4])
        self.assertEqual(c.analysis[-1], self.days[4])

    def test_saturday_session_is_special_and_muhurat_is_out(self):
        fx.add_sessions(self.con, [date(2026, 1, 17)])                      # a Saturday session
        fx.add_sessions(self.con, [date(2026, 1, 18)], kind="muhurat", used=False)
        fx.add_sessions(self.con, [date(2026, 1, 19)])
        c = calendar.load(self.con, date(2026, 1, 19))
        kinds = {s.day: s.kind for s in c.sessions}
        self.assertEqual(kinds[date(2026, 1, 17)], "special")
        self.assertIn(date(2026, 1, 17), c.analysis)
        self.assertNotIn(date(2026, 1, 18), c.analysis)
        self.assertEqual(c.muhurat_before(date(2026, 1, 19)), (date(2026, 1, 18),))

    def test_muhurat_marked_for_analysis_is_refused(self):
        fx.add_sessions(self.con, [date(2026, 1, 18)], kind="muhurat", used=True)
        with self.assertRaises(ValueError):
            calendar.load(self.con, date(2026, 1, 20))

    def test_next_open_skips_weekend_and_holiday(self):
        nxt = calendar.next_open(date(2026, 12, 24))      # Thursday; 25 Dec is a holiday
        self.assertEqual(nxt.day, date(2026, 12, 28))
        self.assertFalse(nxt.provisional)
        self.assertTrue(calendar.next_open(date(2026, 12, 31)).provisional)  # 2027 list is provisional


@unittest.skipIf(fx.duckdb is None, "duckdb not installed")
class PanelTests(unittest.TestCase):
    def setUp(self):
        self.con = fx.fresh_db()
        self.days = fx.weekdays(date(2026, 2, 2), 12)
        fx.add_sessions(self.con, self.days)

    def test_returns_are_one_session_and_gaps_are_unknown(self):
        closes = [100, 101, 102, 103, 104, 105]
        fx.add_path(self.con, "AAA", self.days[:6], closes)
        # BBB skips day 2: its day-3 return would span two sessions, so it is unknown
        fx.add_bar(self.con, self.days[0], "BBB", 50, 50)
        fx.add_bar(self.con, self.days[1], "BBB", 51, 50)
        fx.add_bar(self.con, self.days[3], "BBB", 53, 51)
        p = pit.load(self.con, self.days[5], lookback=6)
        a, b = p.col("AAA"), p.col("BBB")
        self.assertTrue(math.isnan(p.ret[0, a]))                 # first session has no earlier one
        self.assertAlmostEqual(p.ret[1, a], 101 / 100 - 1)
        self.assertAlmostEqual(p.ret[5, a], 105 / 104 - 1)
        self.assertTrue(math.isnan(p.ret[3, b]))
        self.assertTrue(p.ret_reason[3, b].startswith("gap"))
        self.assertEqual(p.ret_reason[2, b], "no trade")
        self.assertTrue(np.isnan(p.raw["close"][2, b]))         # unknown, not zero
        self.assertIsNone(p.ret_reason[1, a])

    def test_split_adjusts_only_from_its_ex_date(self):
        # 1:2 split effective on day 3: NSE's prev_close on day 3 is 100 (= 200 / 2)
        fx.add_bar(self.con, self.days[0], "SPL", 196, 196)
        fx.add_bar(self.con, self.days[1], "SPL", 198, 196)
        fx.add_bar(self.con, self.days[2], "SPL", 200, 198)
        fx.add_bar(self.con, self.days[3], "SPL", 102, 100, volume=200_000)
        fx.add_bar(self.con, self.days[4], "SPL", 103, 102, volume=200_000)
        before = pit.load(self.con, self.days[2], lookback=3)
        np.testing.assert_allclose(before.adjusted("close")[:, 0], [196, 198, 200])
        after = pit.load(self.con, self.days[4], lookback=5)
        j = after.col("SPL")
        np.testing.assert_allclose(after.adjusted("close")[:, j], [98, 99, 100, 102, 103])
        np.testing.assert_allclose(after.adjusted("volume")[:3, j], [200_000] * 3)
        self.assertAlmostEqual(after.ret[3, j], 102 / 100 - 1)  # no fake -49% on the ex-date
        self.assertEqual([(e[0], e[1]) for e in after.events], [("SPL", self.days[3])])
        self.assertAlmostEqual(after.events[0][2], 0.5)

    def test_nothing_after_as_of_changes_the_panel(self):
        fx.add_path(self.con, "AAA", self.days[:8], [100 + i for i in range(8)])
        fx.add_path(self.con, "BBB", self.days[:8], [50 - i for i in range(8)])
        fx.add_index(self.con, self.days[6], "Nifty 500", 20000)
        fx.add_index(self.con, self.days[7], "Nifty 500", 20100)
        clean = pit.load(self.con, self.days[7], lookback=6)
        # the future: more sessions, a split on AAA, a new stock, index rows
        fx.add_bar(self.con, self.days[8], "AAA", 54, 53.5)
        fx.add_bar(self.con, self.days[9], "AAA", 55, 54)
        fx.add_path(self.con, "NEW", self.days[8:12], [10, 11, 12, 13])
        fx.add_index(self.con, self.days[8], "Nifty 500", 30000)
        self.con.execute("INSERT INTO ref.symbol_change VALUES ('BBB', 'CCC', ?)", [self.days[10]])
        dirty = pit.load(self.con, self.days[7], lookback=6)
        self.assertEqual(clean.ids, dirty.ids)
        self.assertEqual(clean.sessions, dirty.sessions)
        for name in pit.FIELDS:
            np.testing.assert_array_equal(clean.raw[name], dirty.raw[name])
            np.testing.assert_array_equal(clean.adjusted(name), dirty.adjusted(name))
        np.testing.assert_array_equal(clean.ret, dirty.ret)
        np.testing.assert_array_equal(clean.index_close["Nifty 500"], dirty.index_close["Nifty 500"])
        self.assertEqual(clean.events, dirty.events)

    def test_muhurat_move_is_folded_into_the_next_session(self):
        con = fx.fresh_db()
        regular = [date(2026, 11, 6), date(2026, 11, 9), date(2026, 11, 11)]
        fx.add_sessions(con, regular)
        fx.add_sessions(con, [date(2026, 11, 8)], kind="muhurat", used=False)
        fx.add_bar(con, regular[0], "AAA", 100, 99)
        fx.add_bar(con, date(2026, 11, 8), "AAA", 102, 100)       # Muhurat: +2%
        fx.add_bar(con, regular[1], "AAA", 103.02, 102)             # next day: +1%
        fx.add_bar(con, regular[2], "AAA", 104, 103.02)
        p = pit.load(con, regular[2], lookback=3)
        self.assertEqual(p.sessions, tuple(regular))
        self.assertAlmostEqual(p.ret[1, 0], 1.02 * 1.01 - 1)
        # a stock that skipped the Muhurat session: its prev_close already spans it
        fx.add_bar(con, regular[0], "BBB", 10, 10)
        fx.add_bar(con, regular[1], "BBB", 10.5, 10)
        p = pit.load(con, regular[1], lookback=2)
        self.assertAlmostEqual(p.ret[1, p.col("BBB")], 0.05)

    def test_rename_keeps_one_security(self):
        fx.add_path(self.con, "OLD", self.days[:3], [10, 11, 12])
        fx.add_bar(self.con, self.days[3], "NEWN", 13, 12)
        self.con.execute("INSERT INTO ref.symbol_change VALUES ('OLD', 'NEWN', ?)", [self.days[3]])
        p = pit.load(self.con, self.days[3], lookback=4)
        self.assertEqual(p.ids, ("NEWN",))
        self.assertAlmostEqual(p.ret[3, 0], 13 / 12 - 1)
        self.assertEqual(list(p.symbol[:, 0]), ["OLD", "OLD", "OLD", "NEWN"])
        # before the rename took effect, the old symbol is its own id: the future rename is not known
        early = pit.load(self.con, self.days[2], lookback=3)
        self.assertEqual(early.ids, ("OLD",))

    def test_isin_identity_when_mapped(self):
        from market_pulse.intelligence import schema as intel_schema
        self.con.execute(intel_schema.DDL)
        fx.add_path(self.con, "OLD", self.days[:2], [10, 11])
        fx.add_bar(self.con, self.days[2], "NEWN", 12, 11)
        self.con.execute("INSERT INTO intel.symbol_history VALUES ('INE000A01011','OLD',?,?)",
                         [self.days[0], self.days[1]])
        self.con.execute("INSERT INTO intel.symbol_history VALUES ('INE000A01011','NEWN',?,NULL)",
                         [self.days[2]])
        p = pit.load(self.con, self.days[2], lookback=3)
        self.assertEqual(p.ids, ("INE000A01011",))
        self.assertAlmostEqual(p.ret[2, 0], 12 / 11 - 1)

    def test_two_rows_same_day_for_one_security_is_refused(self):
        fx.add_bar(self.con, self.days[0], "OLD", 10, 10)
        fx.add_bar(self.con, self.days[0], "NEWN", 10, 10)
        self.con.execute("INSERT INTO ref.symbol_change VALUES ('OLD', 'NEWN', ?)", [self.days[0]])
        with self.assertRaises(ValueError):
            pit.load(self.con, self.days[0], lookback=1)

    def test_short_history_is_flagged_and_not_a_session_is_refused(self):
        fx.add_path(self.con, "AAA", self.days[:3], [1, 2, 3])
        p = pit.load(self.con, self.days[2], lookback=10)
        self.assertFalse(p.complete_history)
        self.assertEqual(p.T, 3)
        with self.assertRaises(KeyError):
            pit.load(self.con, date(2026, 2, 7), lookback=3)

    def test_index_returns(self):
        for d, c in zip(self.days[:3], (100.0, 110.0, 99.0)):
            fx.add_index(self.con, d, "Nifty 500", c)
        fx.add_path(self.con, "AAA", self.days[:3], [1, 2, 3])
        p = pit.load(self.con, self.days[2], lookback=3)
        np.testing.assert_allclose(p.index_ret["Nifty 500"][1:], [0.1, -0.1])


if __name__ == "__main__":
    unittest.main()
