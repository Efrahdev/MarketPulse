"""Tracker item 15: the end-of-day strategy and the daily dashboard rows read split- and bonus-adjusted history."""
from datetime import date, timedelta
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import patch

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse import price_kernel  # noqa: E402
from market_pulse.intelligence.corporate_actions import Event, REGISTER, Registry  # noqa: E402
from market_pulse.intelligence import atlas_inputs  # noqa: E402
from market_pulse.nse import adjust, readings, settings as nse_settings, signals  # noqa: E402
from market_pulse.nse.common import cfg  # noqa: E402

EVIDENCE = ("https://example.org/circular",)
DAYS = [date(2026, 11, 2) + timedelta(days=k) for k in range(40) if (date(2026, 11, 2) + timedelta(days=k)).weekday() < 5]
SPLIT = DAYS[20]          # AAA splits 1:2 (price factor 1/2)
DEMERGER = DAYS[10]       # BBB: an action that cannot be restated
TEST_REGISTER = Registry((Event("AAA", SPLIT, "share_count", EVIDENCE, 1, 2), Event("BBB", DEMERGER, "complex", EVIDENCE)))


def prices():
    """AAA rises 1% a day; its NSE rows halve from the split on (with NSE's previous close already halved)."""
    rows = []
    for symbol in ("AAA", "BBB"):
        for k, day in enumerate(DAYS):
            true_close = 100.0 * 1.01 ** k
            basis = 0.5 if (symbol == "AAA" and day >= SPLIT) else 1.0
            close = true_close * basis
            previous = 100.0 * 1.01 ** (k - 1) * basis
            rows.append({"trade_date": day, "symbol": symbol, "series": "EQ", "open": previous, "high": close * 1.01,
                         "low": previous * 0.99, "close": close, "last": close, "prev_close": previous,
                         "vwap": close, "volume": 1000 / basis, "turnover_rs": 1e5, "trades": 10,
                         "delivery_qty": 500 / basis, "delivery_pct": 50.0, "is_fno": True, "adj_factor": 1.0})
    return pd.DataFrame(rows)


def fno():
    rows = []
    for k, day in enumerate(DAYS):
        basis = 0.5 if day >= SPLIT else 1.0
        oi = (10000 + 100 * k) / basis
        # NSE's change is in the day's own share terms; on the ex-date it may be against the old count (worst case).
        previous = (10000 + 100 * (k - 1)) / (1.0 if day == SPLIT else basis)
        rows.append({"trade_date": day, "symbol": "AAA", "lot_size": 500, "fut_oi_shares": oi,
                     "fut_oi_change_shares": oi - previous, "fut_volume_shares": 2000 / basis,
                     "near_close": 100.0 * 1.01 ** k * basis})
    return pd.DataFrame(rows)


class Restating(TestCase):
    def test_one_register_for_atlas_and_the_strategy(self):
        self.assertEqual(atlas_inputs.REGISTER, REGISTER)
        self.assertEqual(adjust.REGISTER, REGISTER)
        self.assertTrue(adjust.register().events)

    def test_split_rows_are_restated_and_a_complex_action_starts_the_stock_again(self):
        eod, f = adjust.apply(prices(), fno(), TEST_REGISTER)
        aaa = eod[eod.symbol == "AAA"].reset_index(drop=True)
        closes = aaa["close"].to_numpy()
        np.testing.assert_allclose(closes[1:] / closes[:-1], 1.01)   # no fake crash on the ex-date
        np.testing.assert_allclose(aaa["volume"], 2000.0)            # volume in today's share terms
        self.assertEqual(eod[eod.symbol == "BBB"]["trade_date"].min(), DEMERGER)
        ex = f[f.trade_date == SPLIT]
        self.assertTrue(ex["fut_oi_change_shares"].isna().all())
        before = f[f.trade_date == DAYS[19]]
        self.assertAlmostEqual(float(before["fut_oi_shares"].iloc[0]), (10000 + 1900) * 2)
        self.assertAlmostEqual(float(before["near_close"].iloc[0]), 100.0 * 1.01 ** 19 * 0.5)

    def test_strategy_price_signals_see_no_crash(self):
        raw = prices()
        aaa = raw[raw.symbol == "AAA"].reset_index(drop=True)
        self.assertLess(100 * (aaa["close"][20] / aaa["close"][19] - 1), -49)   # the bug: raw closes read a crash
        eod = signals.with_returns(raw, kernel(raw, TEST_REGISTER))           # returns: the one price kernel
        eod, _ = adjust.apply(eod, fno(), TEST_REGISTER)
        adjusted = signals.price_signals(eod, cfg())
        on = lambda frame: frame[(frame.symbol == "AAA") & (frame.trade_date == SPLIT)].iloc[0]
        self.assertAlmostEqual(on(adjusted)["ret_1d_pct"], 1.0, places=6)
        self.assertAlmostEqual(on(adjusted)["ret_5d_pct"], 100 * (1.01 ** 5 - 1), places=6)
        self.assertGreater(on(adjusted)["close_vs_sma20_pct"], 0)    # still above its rising average


def kernel(frame, registry):
    """price_kernel.compute on a frame whose days are all analysis sessions."""
    days = sorted(frame["trade_date"].unique())
    symbols = sorted(frame["symbol"].unique())
    grid = {name: frame.pivot(index="trade_date", columns="symbol", values=name).reindex(index=days, columns=symbols)
            .to_numpy(float) for name in ("open", "high", "low", "close", "prev_close", "volume")}
    return price_kernel.compute(days, days, symbols, grid["open"], grid["high"], grid["low"], grid["close"],
                                grid["prev_close"], grid["volume"], registry)


class Readings(TestCase):
    def setUp(self):
        self.db = duckdb.connect()
        self.db.execute(nse_settings.path("schema_sql").read_text(encoding="utf-8"))
        frame = prices()
        self.db.register("_p", frame)
        self.db.execute("INSERT INTO clean.stock_eod_1d BY NAME SELECT * FROM _p")
        self.db.execute("INSERT INTO ref.trading_day (trade_date, session_type, use_in_analysis) "
                        "SELECT DISTINCT trade_date, 'regular', true FROM _p")

    def test_dashboard_daily_rows_are_restated(self):
        with patch.object(adjust, "register", return_value=TEST_REGISTER):
            cash, _ = readings.daily_readings(self.db, ["AAA", "BBB"], DAYS[0], DAYS[-1])
        aaa = [cash["AAA"][d.isoformat()]["c"] for d in DAYS]
        np.testing.assert_allclose(np.array(aaa[1:]) / np.array(aaa[:-1]), 1.01)
        self.assertEqual(min(cash["BBB"]), DEMERGER.isoformat())

    def test_a_jump_missing_from_the_register_is_reported(self):
        self.db.execute("UPDATE clean.stock_eod_1d SET close = close / 3, prev_close = prev_close / 3, "
                        "high = high / 3, low = low / 3, open = open / 3 WHERE symbol = 'BBB' AND trade_date >= ?", [DAYS[25]])
        found = adjust.unexplained(self.db, TEST_REGISTER)
        self.assertEqual([(s, d) for s, d, *_ in found], [("BBB", DAYS[25])])   # AAA's split is registered
