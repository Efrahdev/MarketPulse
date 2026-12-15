"""Tracker 16 (honest odds) and 17 (act frozen until backtest evidence)."""
import copy
import json
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse import stats  # noqa: E402
from market_pulse.nse import engine as E  # noqa: E402
from market_pulse.nse.common import cfg  # noqa: E402

D0 = date(2026, 6, 1)


def trade(start, end, result, playbook="coiled_breakout", side="long", tide="neutral", band="60-70"):
    return {"signal_date": pd.Timestamp(D0 + timedelta(days=start)), "exit_date": pd.Timestamp(D0 + timedelta(days=end)),
            "result": result, "playbook": playbook, "side": side, "tide": tide, "score_band": band}


def history(n, win_every, spacing=10, hold=5):
    """n trades that never overlap: independent cases equal trades."""
    return pd.DataFrame([trade(i * spacing, i * spacing + hold, "win" if i % win_every else "loss") for i in range(n)])


class Independence(unittest.TestCase):
    def test_overlapping_trades_count_once_by_their_win_share(self):
        g = pd.DataFrame([trade(0, 4, "win"), trade(2, 7, "loss"), trade(7, 9, "win"), trade(10, 12, "win")])
        # 0-4 and 2-7 overlap, 7-9 starts on 7 (not after 7): one cluster of three, 2 wins of 3; then 10-12 alone
        n, w = E.independent(g)
        self.assertEqual(n, 2)
        self.assertAlmostEqual(w, 2 / 3 + 1)

    def test_separate_trades_are_separate_cases(self):
        n, w = E.independent(history(12, 3))
        self.assertEqual(n, 12)
        self.assertEqual(w, 8.0)


class Table(unittest.TestCase):
    def test_jeffreys_on_independent_counts(self):
        c = cfg()
        out = pd.concat([history(12, 3), pd.DataFrame([trade(1, 3, "win")])], ignore_index=True)  # one overlap
        t = E.odds_table(out, D0 + timedelta(days=400), c)
        row = t[t.tide == "all"].iloc[0]
        n, w = E.independent(out)
        self.assertEqual(row.independent, n)
        self.assertEqual(row.cases, 13)
        lo, hi = stats.jeffreys_interval(w, n, c["odds"]["interval"])
        self.assertAlmostEqual(row.p_low, lo)
        self.assertAlmostEqual(row.p_high, hi)
        self.assertAlmostEqual(row.p, (w + 0.5) / (n + 1))
        self.assertTrue(bool(row.provisional))              # 12 < 30

    def test_only_finished_trades_known_by_the_day(self):
        c = cfg()
        out = history(5, 2)
        t = E.odds_table(out, D0 + timedelta(days=16), c)   # only trades exiting by day 16: two of them
        self.assertEqual(int(t[t.tide == "all"].iloc[0].cases), 2)


class Lookup(unittest.TestCase):
    def setUp(self):
        self.c = cfg()

    def test_no_history_means_no_odds(self):
        od = E.lookup_odds(E.odds_table(pd.DataFrame(), D0, self.c), "coiled_breakout", "long", "neutral", "60-70", 2.0, self.c)
        self.assertIsNone(od["p"])
        self.assertAlmostEqual(od["break_even"], 1 / 3)

    def test_prior_sits_at_break_even(self):
        t = E.odds_table(history(10, 10 ** 9), D0 + timedelta(days=400), self.c)  # nine wins in ten (the first loses)
        od = E.lookup_odds(t, "coiled_breakout", "long", "neutral", "60-70", 2.0, self.c)
        k, be = self.c["odds"]["prior_strength"], 1 / 3
        a, b = 9 + 0.5 + k * be, 1 + 0.5 + k * (1 - be)
        self.assertAlmostEqual(od["p"], a / (a + b))
        self.assertLess(od["p"], 0.6)                        # nine wins in ten do not make a sure thing
        self.assertEqual(od["independent"], 10)
        self.assertTrue(od["provisional"])

    def test_no_edge_stays_at_break_even(self):
        t = E.odds_table(history(60, 2), D0 + timedelta(days=1000), self.c)    # 30 wins in 60, R:R 1
        od = E.lookup_odds(t, "coiled_breakout", "long", "neutral", "60-70", 1.0, self.c)
        self.assertAlmostEqual(od["p"], 0.5, places=6)
        self.assertLess(od["p_low"], od["break_even"])


def trigger(**kw):
    row = {"symbol": "AAA", "side": "long", "playbook": "coiled_breakout", "tide": "neutral", "trade_date": D0,
           "entry": 100.0, "stop": 95.0, "target1": 110.0, "conviction": 75.0, "side_threshold": 60.0, "veto": None,
           "sector": "Information Technology", "lot_size": 100}
    row.update(kw)
    return pd.DataFrame([row])


def realised(h, win_r=2.0, loss_r=-1.0):
    """Past cases with their R: a win at the target (R:R 2), a loss at the stop."""
    return h.assign(r_multiple=[win_r if r == "win" else loss_r for r in h.result])


AS_OF = D0 + timedelta(days=2000)


class Decide(unittest.TestCase):
    def setUp(self):
        self.c = cfg()

    def odds(self, n, win_every):
        return E.odds_table(history(n, win_every), AS_OF, self.c)

    def decide(self, n, win_every, c=None, outcomes=None):
        c = c or self.c
        h = history(n, win_every)
        return E.decide(trigger(), E.odds_table(h, AS_OF, c), [], c, realised(h) if outcomes is None else outcomes,
                        AS_OF)

    def test_below_thirty_independent_cases_never_acts(self):
        d = self.decide(20, 10 ** 9)                                  # 19 wins in 20
        self.assertEqual(d.decision.iloc[0], "rejected")
        self.assertIn("only 20 independent past cases", d.reject_reason.iloc[0])

    def test_strong_evidence_is_frozen_not_acted(self):
        d = self.decide(90, 10)                                       # 81 wins in 90, R:R 2
        self.assertTrue(bool(d.passes.iloc[0]))
        self.assertAlmostEqual(d.ev_r.iloc[0], (81 * 2 - 9) / 90)
        self.assertEqual(d.decision.iloc[0], "frozen")
        self.assertEqual(d.reject_reason.iloc[0], E.FROZEN)
        self.assertTrue(pd.isna(d.lots.iloc[0]))

    def test_unfrozen_config_acts(self):
        c = copy.deepcopy(self.c)
        c["odds"]["act_frozen"] = False
        self.assertEqual(self.decide(90, 10, c).decision.iloc[0], "act")

    def test_expected_value_is_realised_not_the_win_rate_formula(self):
        """Plan B3. The old p x R:R - (1 - p) counted every non-win as -1R. Here 45 of 90 cases win 2R at the target
        and the other 45 gapped through the stop and lost 1.6R: the formula said +0.41R and passed; realised it is
        +0.20R per signal, below the 0.25R bar."""
        h = history(90, 2)
        h = h.assign(r_multiple=[2.0 if r == "win" else -1.6 for r in h.result])
        d = E.decide(trigger(), E.odds_table(h, AS_OF, self.c), [], self.c, h, AS_OF)
        self.assertAlmostEqual(d.ev_r.iloc[0], (45 * 2.0 - 45 * 1.6) / 90)
        self.assertGreater(d.p_low.iloc[0], d.break_even.iloc[0])                 # the win rate alone would pass
        self.assertEqual(d.decision.iloc[0], "rejected")
        self.assertIn("realised expectancy +0.20R per signal", d.reject_reason.iloc[0])

    def test_time_exits_keep_their_real_r(self):
        """60 of 90 win 2R; the other 30 are time exits at +0.1R, not -1R: realised 60 x 2 + 30 x 0.1 over 90."""
        h = history(90, 3)
        h = h.assign(result=["win" if r == "win" else "timeout" for r in h.result])
        h = h.assign(r_multiple=[2.0 if r == "win" else 0.1 for r in h.result])
        d = E.decide(trigger(), E.odds_table(h, AS_OF, self.c), [], self.c, h, AS_OF)
        self.assertAlmostEqual(d.ev_r.iloc[0], (60 * 2.0 + 30 * 0.1) / 90)

    def test_no_fills_count_zero_per_signal(self):
        h = realised(history(90, 10))
        h.loc[h.index[:45], ["result", "r_multiple"]] = ["unfilled", None]
        d = E.decide(trigger(), self.odds(90, 10), [], self.c, h, AS_OF)
        filled = h.result != "unfilled"
        self.assertAlmostEqual(d.ev_r.iloc[0], h.loc[filled, "r_multiple"].sum() / 90)
        self.assertAlmostEqual(d.ev_per_trade.iloc[0], h.loc[filled, "r_multiple"].mean())
        self.assertEqual((d.ev_signals.iloc[0], d.ev_filled.iloc[0]), (90, 45))

    def test_cases_finished_after_the_decision_are_not_known(self):
        h = realised(history(90, 10))
        late = h.signal_date > pd.Timestamp(D0 + timedelta(days=400))
        h.loc[late, "r_multiple"] = -5.0                               # a disaster nobody knew of yet
        d = E.decide(trigger(), self.odds(90, 10), [], self.c, h, D0 + timedelta(days=400))
        self.assertAlmostEqual(d.ev_r.iloc[0], h.loc[h.exit_date <= pd.Timestamp(D0 + timedelta(days=400)),
                                                      "r_multiple"].mean())

    def test_without_past_outcomes_nothing_passes(self):
        d = E.decide(trigger(), self.odds(90, 10), [], self.c)
        self.assertFalse(bool(d.passes.iloc[0]))
        self.assertIn("realised expectancy unknown", d.reject_reason.iloc[0])

    def test_config(self):
        o = json.loads((ROOT / "config/nse_strategy.json").read_text(encoding="utf-8"))["odds"]
        self.assertIs(o["act_frozen"], True)
        self.assertEqual(o["min_independent_cases"], 30)
        self.assertNotIn("min_cases_for_proven", o)
        self.assertNotIn("range_z_80", o)


if __name__ == "__main__":
    unittest.main()
