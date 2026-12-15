"""Tracker item 25: the backtest-ready data model (vendor format, expiry calendar, point-in-time F&O list, register)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.backtest import data_model as D  # noqa: E402


def weekdays(a: date, b: date, holidays=()):
    d, out = a, []
    while d <= b:
        if d.weekday() < 5 and d not in holidays:
            out.append(d)
        d += timedelta(days=1)
    return out


class Expiry(unittest.TestCase):
    def test_thursday_until_august_2025_then_tuesday(self):
        s = weekdays(date(2025, 7, 1), date(2025, 10, 31))
        self.assertEqual(D.monthly_expiry(2025, 7, s), date(2025, 7, 31))     # last Thursday
        self.assertEqual(D.monthly_expiry(2025, 8, s), date(2025, 8, 28))     # last Thursday
        self.assertEqual(D.monthly_expiry(2025, 9, s), date(2025, 9, 30))     # last Tuesday, after the switch
        self.assertEqual(D.monthly_expiry(2025, 10, s), date(2025, 10, 28))

    def test_a_holiday_moves_expiry_to_the_previous_session(self):
        s = weekdays(date(2026, 3, 1), date(2026, 3, 31), holidays={date(2026, 3, 31)})
        self.assertEqual(D.monthly_expiry(2026, 3, s), date(2026, 3, 30))     # Tue 31 Mar closed -> Mon 30 Mar

    def test_months_without_sessions_are_refused(self):
        with self.assertRaises(ValueError):
            D.monthly_expiry(2021, 1, weekdays(date(2025, 1, 1), date(2025, 1, 31)))

    def test_vendor_expiries_are_checked_against_the_calendar(self):
        s = weekdays(date(2025, 8, 1), date(2025, 9, 30))
        f = pd.DataFrame({"expiry": ["2025-08-28", "2025-09-30", "2025-09-25"]})
        self.assertEqual(D.check_expiries(f, s), ["expiry 2025-09-25 is not the Sep 2025 monthly expiry (2025-09-30)"])


class Membership(unittest.TestCase):
    def test_point_in_time_membership_from_intervals(self):
        f = pd.DataFrame({"symbol": ["A", "A", "B"], "from": ["2024-01-01", "2025-06-01", "2024-03-01"],
                          "to": ["2024-12-31", None, "2024-09-30"], "source": ["nse circular"] * 3})
        m = D.Membership.from_frame(f)
        self.assertEqual(m.members(date(2024, 6, 3)), {"A", "B"})
        self.assertEqual(m.members(date(2025, 2, 3)), set())                    # A was out between its spans
        self.assertEqual(m.members(date(2026, 1, 5)), {"A"})

    def test_overlapping_intervals_are_refused(self):
        f = pd.DataFrame({"symbol": ["A", "A"], "from": ["2024-01-01", "2024-06-01"], "to": ["2024-12-31", None],
                          "source": ["x", "x"]})
        with self.assertRaises(ValueError):
            D.Membership.from_frame(f)

    def test_membership_inferred_from_futures_rows_breaks_on_a_gap(self):
        days = weekdays(date(2025, 1, 1), date(2025, 1, 10))
        rows = [{"date": d, "symbol": "A"} for d in days] + [{"date": d, "symbol": "B"} for d in days[:3] + days[5:]]
        m = D.Membership.from_futures(pd.DataFrame(rows))
        self.assertTrue(m.member("B", days[2]))
        self.assertFalse(m.member("B", days[3]))
        self.assertTrue(m.member("B", days[5]))
        self.assertEqual(m.spans["A"], [(days[0], days[-1])])


class VendorFormat(unittest.TestCase):
    def good(self):
        return pd.DataFrame({"date": ["2025-01-02", "2025-01-03"], "symbol": ["A", "A"], "open": [10, 11],
                             "high": [11, 12], "low": [9.5, 10.5], "close": [10.5, 11.5], "prev_close": [10, 10.5],
                             "volume": [1000, 1200]})

    def test_a_clean_frame_passes(self):
        self.assertEqual(D.validate("equity_daily", self.good()), [])

    def test_problems_are_listed_not_fixed(self):
        f = self.good()
        f.loc[1, "high"] = 9                       # below the close
        f = pd.concat([f, f.iloc[[0]]])             # a duplicate key
        out = D.validate("equity_daily", f)
        self.assertTrue(any("duplicate" in p for p in out))
        self.assertTrue(any("high/low" in p for p in out))
        self.assertEqual(D.validate("equity_daily", self.good().drop(columns=["prev_close"])),
                         ["missing required column(s): prev_close"])

    def test_futures_need_expiry_lot_size_and_oi(self):
        f = pd.DataFrame({"date": ["2025-09-01"], "symbol": ["A"], "expiry": ["2025-09-30"], "open": [10], "high": [11],
                          "low": [9], "close": [10], "volume_contracts": [5], "lot_size": [500], "oi_contracts": [100]})
        self.assertEqual(D.validate("futures_daily", f), [])
        self.assertTrue(D.validate("futures_daily", f.drop(columns=["lot_size"])))


class Register(unittest.TestCase):
    def test_the_live_register_is_well_formed(self):
        self.assertEqual(D.check_register(), [])

    def test_a_bad_event_is_reported(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "r.json"
            p.write_text(json.dumps({"events": [{"symbol": "X", "ex_date": "2026-01-02", "kind": "share_count",
                                                 "numerator": 0, "denominator": 2, "evidence": []}]}))
            out = D.check_register(p)
        self.assertEqual(len(out), 2)


if __name__ == "__main__":
    unittest.main()
