"""Step 16: walk-forward replay. No look-ahead, next-open fills, honest costs, splits, and reported biases."""
import dataclasses
import math
import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from rulebook_fixtures import factor_market, synthetic_panel, weekdays  # noqa: E402
from market_pulse.rulebook import kernels, replay  # noqa: E402
from market_pulse.rulebook.live import costs as C  # noqa: E402

T = 760


def market(seed=3, T=T, split=None):
    """A factor market with a real intraday range, the Nifty 500 as the equal-weight index, and an optional
    2:1 split (column, row) applied the way NSE publishes it (prices halve, adjusted previous close)."""
    close, tax = factor_market(T, sectors=4, industries=3, per_industry=5, seed=seed)
    rng = np.random.default_rng(seed + 100)
    days = weekdays(date(2021, 1, 4), T)
    p = synthetic_panel(days, tuple(tax), close, turnover=np.full(close.shape, 5e9))
    raw = {k: v.copy() for k, v in p.raw.items()}
    prev = np.vstack([close[:1], close[:-1]])
    op = prev * (1 + rng.normal(0, 0.004, close.shape))
    raw["open"], raw["prev_close"] = op, prev
    raw["prev_close"][0] = np.nan
    raw["high"] = np.maximum(op, close) * 1.006
    raw["low"] = np.minimum(op, close) * 0.994
    factor = np.ones_like(close)
    if split is not None:
        j, d = split
        for f in ("open", "high", "low", "close", "vwap"):
            raw[f][d:, j] /= 2
        raw["prev_close"][d + 1:, j] /= 2
        raw["prev_close"][d, j] = close[d - 1, j] / 2            # NSE's adjusted previous close on the ex-date
        factor[d, j] = 0.5
    idx = 100 * np.cumprod(np.r_[1.0, np.mean(close[1:] / close[:-1], axis=1)])
    p = dataclasses.replace(p, raw=raw, factor=factor, index_close={"Nifty 500": idx})
    return p, tax


def prepared(p, tax):
    return replay.prepare(p, kernels.assumed_reference(p, members=tax, classification=tax))


class NoLookAhead(unittest.TestCase):
    """The evening built from the panel cut at t is the evening built from the full panel."""

    @classmethod
    def setUpClass(cls):
        cls.p, cls.tax = market()
        cls.full = prepared(cls.p, cls.tax)

    def test_prefix_evenings_are_identical(self):
        for t in (560, 640, 700):
            cut = replay.prepare(replay.prefix_panel(self.p, t),
                                 replay.prefix_reference(kernels.assumed_reference(self.p, members=self.tax,
                                                                                   classification=self.tax), t))
            a, b = replay.snapshot(self.full, t), replay.snapshot(cut, t)
            self.assertEqual([(c.security_id, c.lane, c.fresh) for c in a.ranked],
                             [(c.security_id, c.lane, c.fresh) for c in b.ranked])
            np.testing.assert_allclose([c.h40_score for c in a.ranked], [c.h40_score for c in b.ranked],
                                       rtol=0, atol=1e-12)
            self.assertEqual((a.r_positive, a.buyable, a.stress_state), (b.r_positive, b.buyable, b.stress_state))
            for k in ("beta", "vol", "mtv"):
                np.testing.assert_allclose([getattr(a, k)[i] for i in sorted(getattr(a, k))],
                                           [getattr(b, k)[i] for i in sorted(getattr(b, k))], atol=1e-12)
            for i in a.gaps:
                np.testing.assert_array_equal(a.gaps[i], b.gaps[i])


class Walk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p, cls.tax = market()
        cls.inp = prepared(cls.p, cls.tax)
        cls.out = replay.walk(cls.inp, 2_000_000)

    def test_it_trades_and_reports(self):
        s = self.out.stats
        self.assertGreater(s["fills"], 50)
        self.assertEqual(len(self.out.equity), s["sessions"])
        self.assertIn("benchmark:Nifty 500", s)
        self.assertIn("gates", s)
        self.assertTrue(math.isfinite(s["cagr"]))

    def test_every_buy_fills_at_the_next_open_plus_slippage(self):
        col = {i: j for j, i in enumerate(self.p.ids)}
        planned = {(sh.row + 1, o.security_id): o.limit for sh in self.out.sheets for o in sh.orders
                   if o.side == "buy"}
        buys = [f for f in self.out.fills if f.side == "buy" and f.shares > 0]
        self.assertTrue(buys)
        for f in buys:
            self.assertIn((f.row, f.security_id), planned)
            limit = planned[(f.row, f.security_id)]
            self.assertAlmostEqual(f.price, min(self.p.raw["open"][f.row, col[f.security_id]] * 1.0005, limit))
            self.assertLessEqual(f.price, limit + 1e-9)          # never above the limit (review P1.5)
            self.assertAlmostEqual(f.charges, C.charges("buy", f.value, f.day).total)

    def test_never_more_invested_than_equity(self):
        self.assertTrue((self.out.exposure <= 1.0 + 1e-9).all())
        self.assertTrue((self.out.exposure <= self.out.allowed + 0.05).all())   # drift between reviews only

    def test_biases_are_reported(self):
        b = self.out.biases
        self.assertEqual(b["survivorship"]["rows_assumed"], self.out.stats["sessions"])
        self.assertEqual(b["restrictions_unknown_allowed_buys"], b["buys"])   # no lists in this replay
        self.assertIn("dividends", b)
        self.assertGreater(b["tide_unknown_evenings"], 0)                    # 520-session warm-up

    def test_drawdown_and_cagr_helpers(self):
        self.assertEqual(replay.max_drawdown([1, 2, 1, 3])[0], 0.5)
        d = [date(2020, 1, 1), date(2021, 1, 1)]
        self.assertAlmostEqual(replay.cagr([1.0, 1.25], d), 1.25 ** (365.25 / 366) - 1)


class Rules(unittest.TestCase):
    def test_minimum_size_blocks_every_buy_at_the_30pct_cap_with_10_lakh(self):
        """A rulebook interaction worth knowing: 30% / 15 positions = 2% of Rs 10 lakh = Rs 20,000, under the
        Rs 25,000 minimum, so while the tide is in stress (or unknown) no new position is opened. Gap windows
        refresh with the universe, so the first with 500 sessions of history (row 520) is also where the tide's
        warm-up ends: the tide is held at unknown for the whole replay to keep the 30% cap."""
        p, tax = market()
        inp = prepared(p, tax)
        inp.tide["state"] = np.array(["unknown"] * len(inp.tide["state"]), dtype=object)
        out = replay.walk(inp, 1_000_000)
        self.assertEqual(out.stats["fills"], 0)
        self.assertTrue(any("below the minimum" in r for sh in out.sheets for _, r in sh.skipped))
        self.assertGreater(replay.walk(inp, 2_000_000).stats["fills"], 0)

    def test_a_split_on_a_held_stock_leaves_equity_unchanged(self):
        base_p, tax = market()
        inp = prepared(base_p, tax)
        out = replay.walk(inp, 2_000_000)
        fills = [f for f in out.fills if f.shares > 0]
        held = None
        for f in fills:
            if f.side == "buy" and f.row > replay.first_row(inp) + 40:
                d = f.row + 2
                if not [g for g in fills if g.security_id == f.security_id and g.side == "sell"
                        and f.row < g.row <= d]:
                    held = (f.security_id, d)
                    break
        self.assertIsNotNone(held)
        j = list(base_p.ids).index(held[0])
        sp, _ = market(split=(j, held[1]))
        out2 = replay.walk(prepared(sp, tax), 2_000_000)
        k = held[1] - replay.first_row(inp)
        np.testing.assert_allclose(out2.equity[:k + 1], out.equity[:k + 1], rtol=1e-9)
        # without the factor the holding would be worth half on the ex-date and the curves would split there

    def test_data_missing_evening_makes_no_buys(self):
        p, tax = market()
        raw = {k: v.copy() for k, v in p.raw.items()}
        d = 650
        raw["close"][d, 5:] = np.nan
        p = dataclasses.replace(p, raw=raw)
        inp = prepared(p, tax)
        self.assertFalse(inp.data_ok[d])
        out = replay.walk(inp, 2_000_000)
        sheet = next(s for s in out.sheets if s.row == d)
        self.assertFalse([o for o in sheet.orders if o.side == "buy"])


if __name__ == "__main__":
    unittest.main()


class WeekEnd(unittest.TestCase):
    """Review P1.6: the last row of a prefix is a week end only when the exchange calendar says so."""

    def test_last_row_uses_the_calendar(self):
        from datetime import date as D
        tue, fri, thu_before_holiday = D(2026, 12, 8), D(2026, 12, 11), D(2026, 12, 24)
        self.assertFalse(replay._week_end([D(2026, 12, 7), tue], 1))
        self.assertTrue(replay._week_end([D(2026, 12, 10), fri], 1))
        self.assertTrue(replay._week_end([D(2026, 12, 23), thu_before_holiday], 1))   # 25 Dec is a holiday
        self.assertFalse(replay._week_end([tue, D(2026, 12, 9)], 0))

    def test_prefix_and_full_panel_agree(self):
        from datetime import date as D
        full = [D(2026, 12, 7), D(2026, 12, 8), D(2026, 12, 9), D(2026, 12, 10), D(2026, 12, 11), D(2026, 12, 14)]
        for t in range(len(full) - 1):
            self.assertEqual(replay._week_end(full[:t + 1], t), replay._week_end(full, t), full[t])
