"""Step 14: the portfolio engine on hand-built evenings."""
import sys
import unittest
import unittest.mock
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.rulebook.live import costs as C, portfolio as P  # noqa: E402
from market_pulse.rulebook.live.lanes import Candidate  # noqa: E402

IDS = [f"S{k}" for k in range(8)]
DAY0 = date(2026, 1, 5)


def snap(row, *, close=None, ranked=IDS, r_pos=None, sector=None, industry=None, stress="calm", vol=0.20,
         restricted=None, results=(), buyable=None, review=False):
    close = close or {i: 100.0 for i in IDS}
    cands = [Candidate(k + 1, i, i, "A", None, 1.0 - k * 0.01, 1e10, 6) for k, i in enumerate(ranked)]
    return P.Snapshot(
        row=row, day=DAY0 + timedelta(days=row), ranked=cands,
        r_positive=set(ranked if r_pos is None else r_pos),
        buyable=buyable or {i: True for i in IDS}, restricted=restricted or {}, results_soon=set(results),
        close=close, factor={}, beta={i: 1.0 for i in IDS}, vol={i: vol for i in IDS},
        gaps={i: np.zeros(500) for i in IDS}, mtv={i: 1e10 for i in IDS},
        sector=sector or {i: f"Sector {k}" for k, i in enumerate(IDS)},
        industry=industry or {i: f"Industry {k}" for k, i in enumerate(IDS)},
        stress_state=stress, review_written=review)


def opens(price=100.0, ids=IDS):
    return {i: (price, price * 1.01, price * 0.99, price) for i in ids}


class FirstEvening(unittest.TestCase):
    def test_buys_three_at_the_sleeve_share_of_the_binding_cap(self):
        e = P.Engine(1_000_000)
        sheet = e.evening(snap(0))
        buys = [o for o in sheet.orders if o.side == "buy"]
        self.assertEqual([o.security_id for o in buys], ["S0", "S1", "S2"])
        self.assertEqual(sheet.allowed.binding, "volatility")
        x = 0.08 / (0.20 * np.sqrt(0.4 + 0.6 / 3))
        self.assertAlmostEqual(sheet.allowed.exposure, x)
        self.assertEqual(buys[0].shares, int(1_000_000 * x / 15 // 100))

    def test_fill_at_open_plus_slippage_with_charges(self):
        e = P.Engine(1_000_000)
        e.evening(snap(0))
        fills = e.open_session(1, DAY0 + timedelta(days=1), opens())
        f = fills[0]
        self.assertAlmostEqual(f.price, 100.0)        # open 100 plus slippage, capped at the limit (no up gaps: 100)
        self.assertAlmostEqual(f.charges, C.charges("buy", f.value, f.day).total)
        spent = sum(x.value + x.charges for x in fills)
        self.assertAlmostEqual(e.cash, 1_000_000 - spent)
        self.assertEqual(e.positions["S0"].buy_row, 1)

    def test_stress_regime_caps_at_thirty_percent(self):
        sheet = P.Engine(1_000_000).evening(snap(0, stress="stress"))
        self.assertEqual((sheet.allowed.binding, sheet.allowed.exposure), ("stress", 0.30))


class GapUpEntry(unittest.TestCase):
    """Fix 1 (outside review): a pre-open limit order sized at the limit, so a gap-up cannot overspend."""

    def gappy(self, row=0):
        s = snap(row)
        g = np.zeros(500)
        g[:10] = 0.05                                       # 2% of days gapped up 5%: Q99 = 5%
        return P.Snapshot(**{**s.__dict__, "gaps": {i: g for i in IDS}})

    def test_limit_is_close_times_one_plus_the_99th_percentile_up_gap(self):
        from market_pulse.rulebook.live import sizing as S
        g = np.zeros(500)
        g[:10] = 0.05
        limit, u, how = S.entry_limit(100.0, g)
        self.assertAlmostEqual(u, float(np.quantile(g, 0.99)))
        self.assertAlmostEqual(limit, 100.0 * (1 + u))
        self.assertEqual(how, "Q99 of 500 gaps in 500 sessions")
        self.assertTrue(np.isnan(S.entry_limit(100.0, [0.01, 0.07, -0.2])[0]))     # short history: not bought
        self.assertTrue(np.isnan(S.entry_limit(100.0, [])[0]))
        self.assertEqual(S.entry_limit(100.0, -np.ones(500) * 0.01)[1], 0.0)

    def test_a_fill_at_the_limit_spends_no_more_than_the_r5_amount(self):
        e = P.Engine(1_000_000)
        sheet = e.evening(self.gappy())
        buys = [o for o in sheet.orders if o.side == "buy"]
        amount = 1_000_000 * sheet.allowed.exposure / 15
        for o in buys:
            self.assertAlmostEqual(o.limit, 100.0 * 1.05)
            self.assertLessEqual(o.shares * o.limit * (1 + C.SLIPPAGE), amount + 1e-6)
        fills = e.open_session(1, DAY0 + timedelta(days=1), opens(price=104.99))
        self.assertTrue(all(f.shares > 0 for f in fills))
        for f in fills:
            self.assertLessEqual(f.value, amount + 1e-6)

    def test_a_buy_never_fills_above_its_limit(self):
        """Review P1.5: an open just under the limit plus slippage would cost more than the limit; it is capped."""
        e = P.Engine(1_000_000)
        e.evening(self.gappy())
        fills = e.open_session(1, DAY0 + timedelta(days=1), opens(price=104.99))
        self.assertTrue(fills)
        for f in fills:
            self.assertLessEqual(f.price, 105.0 + 1e-9)
            self.assertAlmostEqual(f.price, min(104.99 * (1 + C.SLIPPAGE), 105.0))
            self.assertTrue(f.proxy)               # no band was given: the open was checked by the proxy

    def test_a_split_at_the_open_restates_a_planned_buy(self):
        e = P.Engine(1_000_000)
        sheet = e.evening(self.gappy())
        o = [o for o in sheet.orders if o.side == "buy"][0]
        fills = e.open_session(1, DAY0 + timedelta(days=1), opens(price=52.0), factors={o.security_id: 0.5})
        f = [f for f in fills if f.security_id == o.security_id][0]
        self.assertEqual(f.shares, 2 * o.shares)
        self.assertLessEqual(f.value, o.shares * o.limit * (1 + C.SLIPPAGE) + 1e-6)

    def test_an_open_above_the_limit_is_a_no_fill(self):
        e = P.Engine(1_000_000)
        e.evening(self.gappy())
        fills = e.open_session(1, DAY0 + timedelta(days=1), opens(price=112.0))
        self.assertEqual(fills, [])
        self.assertTrue(all(f.shares == 0 and f.reason.startswith("no fill: opened above the limit")
                            for f in e.fills))
        self.assertEqual(e.positions, {})
        self.assertAlmostEqual(e.cash, 1_000_000)


def run_days(e, n, start=0, **kw):
    sheets = []
    for row in range(start, start + n):
        sheets.append(e.evening(snap(row, **kw)))
        e.open_session(row + 1, DAY0 + timedelta(days=row + 1), opens())
    return sheets


class Reviews(unittest.TestCase):
    def test_first_review_on_the_fifth_session_sells_a_stock_no_longer_r_plus(self):
        e = P.Engine(1_000_000)
        run_days(e, 5)                                      # rows 0-4: one sleeve bought each evening
        self.assertEqual(len(e.positions), 8)
        sheet = e.evening(snap(5, r_pos=[i for i in IDS if i != "S0"]))
        sells = {o.security_id: o.reason for o in sheet.orders if o.side == "sell"}
        self.assertEqual(sells, {"S0": "R8: no longer R+"})

    def test_twenty_session_limit_then_five_session_wait(self):
        e = P.Engine(1_000_000)
        run_days(e, 20)
        sheet = e.evening(snap(20))
        sells = {o.security_id: o.reason for o in sheet.orders if o.side == "sell"}
        self.assertEqual(sells.get("S0"), "R8: 20-session limit")
        self.assertNotIn("S0", [o.security_id for o in sheet.orders if o.side == "buy"])
        e.open_session(21, DAY0 + timedelta(days=21), opens())
        self.assertEqual(e.wait_until["S0"], 24)

    def test_when_caps_fall_the_rest_after_the_first_misfit_are_sold(self):
        """Review 3, point 8. Rulebook R8: "holdings under review are kept in rank order only while the book stays
        within the allowed exposure; the rest are sold." S0 (rank 1) no longer fits; S1 is smaller and would fit,
        but it ranks below the first misfit, so it is sold too."""
        import dataclasses
        from market_pulse.rulebook.live import exposure as X
        e = P.Engine(1_000_000)
        run_days(e, 5)
        close = {i: 100.0 for i in IDS}
        close["S1"] = 90.0                                  # smaller, still above the 12% disaster line
        v = {i: e.positions[i].shares * close[i] for i in e.positions}
        equity = e.cash + sum(v.values())
        others = sum(v.values()) - (v["S0"] + v["S1"] + v["S2"])
        room = 0.95 * v["S0"]                               # S0 does not fit; S1 alone would
        self.assertLess(v["S1"], room)
        real = X.allowed

        def squeezed(**kw):
            return dataclasses.replace(real(**kw), exposure=(room + others) / equity)
        with unittest.mock.patch.object(P.X, "allowed", side_effect=squeezed):
            sheet = e.evening(snap(5, close=close))
        sells = {o.security_id: o.reason for o in sheet.orders if o.side == "sell"}
        why = "R8: caps fell, kept in rank order within allowed exposure"
        self.assertEqual({k: sells.get(k) for k in ("S0", "S1", "S2")}, {"S0": why, "S1": why, "S2": why})

    def test_results_meeting_within_five_sessions_sells_and_blocks(self):
        e = P.Engine(1_000_000)
        run_days(e, 5)
        sheet = e.evening(snap(5, results=["S1"]))
        sells = {o.security_id: o.reason for o in sheet.orders if o.side == "sell"}
        self.assertEqual(sells.get("S1"), "R8: results meeting within 5 sessions")


class Exits(unittest.TestCase):
    def test_disaster_exit_any_evening(self):
        e = P.Engine(1_000_000)
        run_days(e, 2)
        close = {i: 100.0 for i in IDS}
        close["S0"] = e.positions["S0"].buy_price * 0.88
        sheet = e.evening(snap(2, close=close))
        self.assertIn(("S0", "R8: disaster exit, 12% below buy price"),
                      [(o.security_id, o.reason) for o in sheet.orders if o.side == "sell"])

    def test_forced_exit_on_asm(self):
        e = P.Engine(1_000_000)
        run_days(e, 1)
        sheet = e.evening(snap(1, restricted={"S2": ("on the ASM list",)}))
        self.assertIn("R8: forced exit, on the ASM list",
                      [o.reason for o in sheet.orders if o.security_id == "S2"])

    def test_locked_sell_is_retried(self):
        e = P.Engine(1_000_000)
        run_days(e, 1)
        e.evening(snap(1, restricted={"S2": ("on the GSM list",)}))
        prices = opens()
        prices["S2"] = (90.0, 90.0, 90.0, 100.0)          # one price all day below the previous close
        e.open_session(2, DAY0 + timedelta(days=2), prices)
        self.assertIn("S2", e.positions)
        sheet = e.evening(snap(2))
        self.assertIn("retried after a locked open", [o for o in sheet.orders if o.security_id == "S2"][0].reason)

    def test_eight_percent_drawdown_sells_everything_and_buys_nothing(self):
        e = P.Engine(1_000_000)
        run_days(e, 5)
        sheet = e.evening(snap(5, close={i: 10.0 for i in IDS}))
        self.assertEqual(e.ladder.level, 3)
        self.assertEqual({o.side for o in sheet.orders}, {"sell"})
        self.assertEqual(len([o for o in sheet.orders]), len(e.positions))


class Limits(unittest.TestCase):
    def test_three_per_industry(self):
        e = P.Engine(1_000_000)
        ind = {i: "Banks" for i in IDS}
        sheets = run_days(e, 2, industry=ind)
        self.assertEqual(sum(o.side == "buy" for o in sheets[0].orders), 3)
        self.assertEqual(sum(o.side == "buy" for o in sheets[1].orders), 0)
        self.assertIn("R4: already 3 stocks from this industry", [r for _, r in sheets[1].skipped])

    def test_not_buyable_or_held_is_skipped(self):
        e = P.Engine(1_000_000)
        sheet = e.evening(snap(0, buyable={i: i != "S0" for i in IDS}))
        self.assertEqual([o.security_id for o in sheet.orders], ["S1", "S2", "S3"])


if __name__ == "__main__":
    unittest.main()
