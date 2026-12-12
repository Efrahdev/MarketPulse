"""Historical evaluation of a replay: net returns, costs, drawdown, capital use and benchmark comparison."""
import math
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse.rulebook import evaluation as E, replay  # noqa: E402
from market_pulse.rulebook.live import costs as C  # noqa: E402
from market_pulse.rulebook.live.portfolio import Fill  # noqa: E402


def result(equity, *, fills=(), exposure=None, allowed=None, bench=None, start=date(2022, 1, 3), step=1):
    days = [start + timedelta(days=step * k) for k in range(len(equity))]
    n = len(equity)
    return SimpleNamespace(sessions=days, equity=np.asarray(equity, float),
                           exposure=np.asarray(exposure if exposure is not None else [1.0] * n, float),
                           allowed=np.asarray(allowed if allowed is not None else [1.0] * n, float),
                           fills=list(fills), benchmark=bench or {})


class Gold(unittest.TestCase):
    def test_drawdown_episode_dates_and_underwater_length(self):
        r = result([100, 120, 90, 110, 125, 100, 105])
        d = E.drawdowns(r.equity, r.sessions)
        self.assertAlmostEqual(d["max_drawdown"], 0.25)
        self.assertEqual(d["peak_on"], r.sessions[1].isoformat())
        self.assertEqual(d["trough_on"], r.sessions[2].isoformat())
        self.assertEqual(d["recovered_on"], r.sessions[4].isoformat())
        self.assertEqual(d["episodes"], 2)
        self.assertEqual(d["longest_underwater_sessions"], 3)     # left the peak at 1, regained it at 4
        self.assertTrue(d["still_under_water"])
        self.assertAlmostEqual(d["underwater_share"], 4 / 7)

    def test_a_curve_that_never_falls_has_no_drawdown(self):
        d = E.drawdowns([1, 2, 3], [date(2022, 1, k) for k in (3, 4, 5)])
        self.assertEqual(d["max_drawdown"], 0.0)
        self.assertEqual(d["episodes"], 0)

    def test_cagr_over_exactly_one_year(self):
        r = result([100, 110], step=365)
        out = E.evaluate(r, 100)
        self.assertAlmostEqual(out["returns"]["cagr_net"], 1.1 ** (365.25 / 365) - 1, places=12)
        self.assertAlmostEqual(out["returns"]["total_net"], 0.10, places=12)

    def test_costs_split_into_charges_and_slippage_and_are_added_back(self):
        d0 = date(2022, 1, 3)
        buy = Fill(1, d0 + timedelta(days=1), "buy", "X", 100, 100 * (1 + C.SLIPPAGE), 100 * 100 * (1 + C.SLIPPAGE),
                   20.0, "entry")
        sell = Fill(2, d0 + timedelta(days=2), "sell", "X", 100, 110 * (1 - C.SLIPPAGE),
                    100 * 110 * (1 - C.SLIPPAGE), 30.0, "exit")
        r = result([10_000, 10_000, 10_900], fills=[buy, sell])
        out = E.evaluate(r, 10_000)
        self.assertAlmostEqual(out["costs"]["charges"], 50.0)
        self.assertAlmostEqual(out["costs"]["slippage"], 100 * 100 * C.SLIPPAGE + 100 * 110 * C.SLIPPAGE, places=6)
        self.assertGreater(out["returns"]["cagr_costs_added_back"], out["returns"]["cagr_net"])
        self.assertAlmostEqual(out["returns"]["cost_drag_cagr"],
                               out["returns"]["cagr_costs_added_back"] - out["returns"]["cagr_net"])

    def test_a_fill_without_shares_costs_nothing(self):
        f = Fill(1, date(2022, 1, 4), "buy", "X", 0, 0.0, 0.0, 0.0, "no fill: locked")
        self.assertEqual(E.slippage(f), 0.0)

    def test_benchmark_identical_to_the_strategy(self):
        eq = 100 * np.cumprod(1 + np.r_[0, np.random.default_rng(1).normal(0, 0.01, 300)])
        r = result(eq, bench={"same": eq / eq[0], "double": None})
        r.benchmark = {"same": eq / eq[0]}
        b = E.evaluate(r, 100)["benchmarks"]["same"]
        self.assertAlmostEqual(b["excess_cagr"], 0.0, places=12)
        self.assertAlmostEqual(b["beta"], 1.0, places=12)
        self.assertAlmostEqual(b["tracking_error"], 0.0, places=12)
        self.assertAlmostEqual(b["up_capture"], 1.0, places=12)
        self.assertAlmostEqual(b["down_capture"], 1.0, places=12)

    def test_half_leverage_benchmark_gives_beta_two(self):
        rng = np.random.default_rng(4)
        b = rng.normal(0, 0.01, 400)
        strat = 100 * np.cumprod(1 + np.r_[0, 2 * b])
        bench = np.cumprod(1 + np.r_[0, b])
        out = E.evaluate(result(strat, bench={"idx": bench}), 100)["benchmarks"]["idx"]
        self.assertAlmostEqual(out["beta"], 2.0, places=9)
        self.assertAlmostEqual(out["correlation"], 1.0, places=9)
        self.assertAlmostEqual(out["up_capture"], 2.0, places=9)

    def test_capital_use(self):
        r = result([100] * 5, exposure=[0.2, 0.4, 0.6, 0.8, 1.0], allowed=[0.5, 0.5, 1.0, 1.0, 1.0])
        cu = E.evaluate(r, 100)["capital_use"]
        self.assertAlmostEqual(cu["mean_exposure"], 0.6)
        self.assertAlmostEqual(cu["share_under_half_invested"], 0.4)
        self.assertAlmostEqual(cu["mean_unused_allowance"], (0.3 + 0.1 + 0.4 + 0.2 + 0) / 5)


class OnAReplay(unittest.TestCase):
    """The block on a real synthetic replay agrees with the replay's own statistics."""

    @classmethod
    def setUpClass(cls):
        from test_rulebook_replay import market, prepared
        p, tax = market(seed=11, T=520)
        cls.res = replay.walk(prepared(p, tax), 1_000_000.0)
        cls.ev = E.evaluate(cls.res, 1_000_000.0)

    def test_matches_replay_statistics(self):
        s = self.res.stats
        self.assertAlmostEqual(self.ev["returns"]["cagr_net"], s["cagr"], places=12)
        self.assertAlmostEqual(self.ev["drawdown"]["max_drawdown"], s["max_drawdown"], places=12)
        self.assertAlmostEqual(self.ev["costs"]["charges"], s["charges"], places=6)
        self.assertAlmostEqual(self.ev["capital_use"]["mean_exposure"], s["average_exposure"], places=12)
        for name in self.res.benchmark:
            self.assertAlmostEqual(self.ev["benchmarks"][name]["cagr"], s[f"benchmark:{name}"]["cagr"], places=12)

    def test_costs_are_never_negative_and_added_back_curve_dominates(self):
        self.assertGreaterEqual(self.ev["costs"]["total"], 0.0)
        self.assertGreaterEqual(self.ev["returns"]["cagr_costs_added_back"], self.ev["returns"]["cagr_net"])
        self.assertTrue(all(math.isfinite(v) for v in self.ev["capital_use"].values()))


if __name__ == "__main__":
    unittest.main()
