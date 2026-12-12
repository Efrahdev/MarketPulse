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
class RegisteredActions(unittest.TestCase):
    """Regression expectations from Arhaan's audit of NSE's raw EQ bhavcopies (12 December 2026): on all nine 2026
    event rows the ex-date previous close equals the previous session's raw close (NSE did not rebase it). Seven
    share-count factors are confirmed, VEDL is an unresolved complex action, and TECHM is the 1:1 bonus of NSE
    circular FAOP77656 (raw previous close 1,813.90, open 911.00, close 950.50)."""
    # symbol, ex-date, numerator, denominator, raw prior close, comparable prior close (INR)
    SHARE = (("MCX", date(2026, 1, 2), 1, 5, 10989.00, 2197.80),
             ("KOTAKBANK", date(2026, 1, 14), 1, 5, 2132.60, 426.52),
             ("ANGELONE", date(2026, 2, 26), 1, 10, 2489.90, 248.99),
             ("LICI", date(2026, 5, 29), 1, 2, 830.00, 415.00),
             ("ANANDRATHI", date(2026, 6, 3), 1, 2, 3539.30, 1769.65),
             ("TRENT", date(2026, 6, 4), 2, 3, 4257.60, 2838.40),
             ("CUB", date(2026, 6, 12), 3, 4, 256.80, 192.60))
    VEDL = ("VEDL", date(2026, 4, 30), 773.60, 271.55)
    TECHM = ("TECHM", date(2026, 11, 30), 1813.90, 911.00, 950.50, 924.45)

    @classmethod
    def register(cls):
        from market_pulse.intelligence.corporate_actions import Event, Registry
        ev = [Event(s, d, "share_count", (f"https://example.invalid/{s}",), numerator=n, denominator=m)
              for s, d, n, m, _, _ in cls.SHARE]
        ev.append(Event(cls.VEDL[0], cls.VEDL[1], "complex", ("https://example.invalid/VEDL",)))
        ev.append(Event("TECHM", cls.TECHM[1], "share_count",
                        ("https://nsearchives.nseindia.com/content/circulars/FAOP77656.pdf",),
                        numerator=1, denominator=2))
        return Registry(tuple(ev))

    def build(self, techm_prev_close=None):
        con = fx.fresh_db()
        days = fx.weekdays(date(2025, 12, 29), 245)
        fx.add_sessions(con, days)
        nxt = {d: days[i + 1] for i, d in enumerate(days[:-1])}
        prv = {d: days[i - 1] for i, d in enumerate(days[1:], 1)}
        for s, d, n, m, raw_prior, comparable in self.SHARE:
            close = comparable * 1.01
            fx.add_bar(con, prv[d], s, raw_prior, raw_prior)
            fx.add_bar(con, d, s, close, raw_prior, open_=comparable)       # previous close not rebased
            fx.add_bar(con, nxt[d], s, close, close)
        s, d, raw_prior, close = self.VEDL
        fx.add_bar(con, prv[d], s, raw_prior, raw_prior)
        fx.add_bar(con, d, s, close, raw_prior)
        fx.add_bar(con, nxt[d], s, close, close)
        s, d, raw_prior, open_, close, after = self.TECHM
        fx.add_bar(con, prv[d], s, raw_prior, raw_prior)
        fx.add_bar(con, d, s, close, raw_prior if techm_prev_close is None else techm_prev_close, open_=open_)
        fx.add_bar(con, nxt[d], s, after, close)
        as_of = nxt[d]
        return pit.load(con, as_of, lookback=days.index(as_of) + 1)

    def test_unrebased_resets_get_the_register_factor_once(self):
        from market_pulse.rulebook.live import sizing as SZ
        p = self.build()
        row = {d: t for t, d in enumerate(p.sessions)}
        t, j = row[self.TECHM[1]], p.col("TECHM")
        self.assertAlmostEqual(p.ret[t, j], 950.50 / 1813.90 - 1, places=12)           # raw ratio, -47.5991%
        self.assertAlmostEqual(p.ret[t, j], -0.475991, places=6)
        self.assertEqual(p.factor[t, j], 1.0)
        reg = self.register()
        before = SZ.action_breaks(p, reg)
        q, audit = pit.apply_actions(p, reg)
        self.assertEqual({k: audit[k] for k in ("applied", "source_adjusted", "factor_mismatch", "unresolved",
                                               "event_not_in_panel")},
                         {"applied": 8, "source_adjusted": 0, "factor_mismatch": 0, "unresolved": 1,
                          "event_not_in_panel": 0})
        self.assertEqual(q.register, reg.fingerprint)
        # TECHM: +4.8018% on the comparable basis, prior close 906.95; the next day is untouched
        self.assertAlmostEqual(q.ret[t, j], 950.50 / 906.95 - 1, places=12)
        self.assertAlmostEqual(q.ret[t, j], 0.048018, places=6)
        self.assertEqual(q.factor[t, j], 0.5)
        self.assertAlmostEqual(q.adjusted("close")[t - 1, j], 906.95, places=9)
        self.assertEqual(q.ret[t + 1, j], p.ret[t + 1, j])
        self.assertAlmostEqual(q.ret[t + 1, j], 924.45 / 950.50 - 1, places=12)
        for s, d, n, m, raw_prior, comparable in self.SHARE:
            k, c = row[d], p.col(s)
            self.assertAlmostEqual(raw_prior * n / m, comparable, delta=0.005, msg=s)   # Arhaan's comparable close
            self.assertAlmostEqual(q.ret[k, c], 0.01, places=12, msg=s)
            self.assertEqual(q.factor[k, c], n / m, msg=s)
            self.assertAlmostEqual(q.adjusted("close")[k - 1, c], comparable, delta=0.005, msg=s)
        k, c = row[self.VEDL[1]], p.col("VEDL")
        self.assertTrue(math.isfinite(p.ret[k, c]))
        self.assertTrue(math.isnan(q.ret[k, c]))
        self.assertEqual(q.ret_reason[k, c], "corporate action: unresolved complex action")
        self.assertEqual(q.factor[k, c], 1.0)
        # raw prices never change, and the factor is never applied twice
        for name in p.raw:
            np.testing.assert_array_equal(q.raw[name], p.raw[name])
        with self.assertRaises(ValueError):
            pit.apply_actions(q, reg)
        # gaps: all nine stay unknown, read from raw prices, before and after the factors are applied
        mask, counts = SZ.action_breaks(q, reg)
        np.testing.assert_array_equal(mask, before[0])
        self.assertEqual(counts, before[1])
        self.assertEqual(counts["share_unit_unadjusted"], 8)
        self.assertEqual(counts["unresolved_action"], 1)
        g = SZ.panel_gaps(q, reg)
        self.assertEqual(int(mask.sum()), 9)
        self.assertTrue(np.isnan(g[mask]).all())
        self.assertAlmostEqual(SZ.panel_gaps(q)[t, j], 911.00 / 1813.90 - 1, places=12)  # what the raw gap would be

    def test_rebased_source_is_left_alone(self):
        from market_pulse.rulebook.live import sizing as SZ
        p = self.build(techm_prev_close=906.95)
        t, j = list(p.sessions).index(self.TECHM[1]), p.col("TECHM")
        self.assertEqual(p.factor[t, j], 906.95 / 1813.90)
        self.assertAlmostEqual(p.ret[t, j], 950.50 / 906.95 - 1, places=12)
        q, audit = pit.apply_actions(p, self.register())
        self.assertEqual((audit["applied"], audit["source_adjusted"]), (7, 1))
        self.assertEqual(q.ret[t, j], p.ret[t, j])
        self.assertEqual(q.factor[t, j], p.factor[t, j])
        mask, counts = SZ.action_breaks(q, self.register())
        self.assertFalse(mask[t, j])
        self.assertEqual(counts["share_unit_adjusted"], 1)
        self.assertAlmostEqual(SZ.panel_gaps(q, self.register())[t, j], 911.00 / 906.95 - 1, places=12)

    def test_wrong_factor_and_off_calendar_date(self):
        from market_pulse.intelligence.corporate_actions import Event, Registry
        p = self.build(techm_prev_close=1813.90 / 3)
        t, j = list(p.sessions).index(self.TECHM[1]), p.col("TECHM")
        q, audit = pit.apply_actions(p, self.register())
        self.assertEqual(audit["factor_mismatch"], 1)
        self.assertTrue(math.isnan(q.ret[t, j]))
        sat = Registry((Event("TECHM", date(2026, 11, 28), "share_count", ("https://example.invalid/x",),
                              numerator=1, denominator=2),))
        with self.assertRaises(ValueError):
            pit.apply_actions(p, sat)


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
