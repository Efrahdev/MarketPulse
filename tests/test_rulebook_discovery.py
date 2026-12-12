"""Fix 8: the early-discovery test (lead time, false alarms, move already gone) and the four-arm factorial test
(resilience x delivery x compression). Research only."""
import sys
import types
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_rulebook_replay import market, prepared  # noqa: E402
from market_pulse.rulebook.challengers import discovery as D  # noqa: E402


class LeadTimes(unittest.TestCase):
    def test_by_hand(self):
        T, N = 100, 4
        ev = np.zeros((T, N), bool)
        lead = np.zeros((T, N), bool)
        ev[10, 0] = True; lead[17, 0] = True            # turns L+ seven sessions later
        ev[10, 1] = True; lead[10, 1] = True            # already a leader on the event day
        ev[10, 2] = True                                # never turns, window complete -> a miss
        ev[80, 3] = True                                # never turns, window runs past the data -> not counted
        r, c, already, reached, lag = D.lead_times(ev, lead, follow=60)
        got = {int(ci): (bool(a), x, int(g)) for ci, a, x, g in zip(c, already, reached, lag)}
        self.assertEqual(got[0], (False, True, 7))
        self.assertEqual(got[1], (True, None, 0))
        self.assertEqual(got[2], (False, False, -1))
        self.assertEqual(got[3], (False, None, -1))

    def test_l_plus_after_the_window_is_a_miss(self):
        ev = np.zeros((200, 1), bool); lead = np.zeros((200, 1), bool)
        ev[10, 0] = True; lead[71, 0] = True            # 61 sessions later
        _, _, _, reached, lag = D.lead_times(ev, lead, follow=60)
        self.assertEqual((reached[0], int(lag[0])), (False, -1))


class HeadStartAndRunUp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p, _ = market(seed=7)

    def test_head_start_by_hand(self):
        p = self.p
        within = np.ones((p.T, p.N), bool)
        t, i, g = 50, 3, 9
        hs = D.head_start(p, within, np.array([t]), np.array([i]), np.array([g]))
        lo = np.log(p.raw["open"])
        r = lo[t + g + 1] - lo[t + 1]
        self.assertAlmostEqual(hs[0], r[i] - r.mean(), places=12)
        self.assertTrue(np.isnan(D.head_start(p, within, np.array([t]), np.array([i]), np.array([-1]))[0]))
        self.assertTrue(np.isnan(D.head_start(p, within, np.array([p.T - 3]), np.array([i]), np.array([5]))[0]))

    def test_run_up_is_market_relative_and_causal(self):
        p = self.p
        within = np.ones((p.T, p.N), bool)
        ru = D.run_up(p, within)
        t = 200
        raw = np.log(p.raw["close"][t] / p.raw["close"][t - 60])
        np.testing.assert_allclose(ru[t], raw - raw.mean(), atol=1e-12)
        self.assertTrue(np.isnan(ru[:60]).all())
        saved = p.raw["close"].copy()
        try:
            p.raw["close"][t + 1:] *= 1.9
            again = D.run_up(p, within)
        finally:
            p.raw["close"][:] = saved
        np.testing.assert_array_equal(ru[:t + 1], again[:t + 1])

    def test_split_does_not_move_run_up(self):
        p0, _ = market(seed=7)
        p1, _ = market(seed=7, split=(2, 300))
        w = np.ones((p0.T, p0.N), bool)
        np.testing.assert_allclose(D.run_up(p0, w)[:, 2], D.run_up(p1, w)[:, 2], atol=1e-9)


class Factorial(unittest.TestCase):
    def test_planted_effects_are_recovered(self):
        rng = np.random.default_rng(11)
        T, N, h = 600, 60, 5
        d = rng.integers(0, 2, (T, N)).astype(float)
        c = rng.integers(0, 2, (T, N)).astype(float)
        y = rng.normal(0, 0.01, (T, N)) + rng.normal(0, 0.02, (T, 1))   # a common date effect cancels
        y += 0.002 * d + 0.001 * c + 0.004 * d * c
        rows = {r["contrast"]: r for r in D.factorial_from(y, d, c, np.ones((T, N), bool), h, draws=400)}
        self.assertAlmostEqual(rows["main_delivery"]["estimate"], 0.002 + 0.004 / 2, delta=0.0006)
        self.assertAlmostEqual(rows["main_compression"]["estimate"], 0.001 + 0.004 / 2, delta=0.0006)
        self.assertAlmostEqual(rows["interaction"]["estimate"], 0.004, delta=0.0012)
        self.assertLess(rows["interaction"]["p"], 0.01)
        self.assertEqual(rows["interaction"]["dates_all_four_cells"], T)

    def test_one_date_by_hand_and_empty_cells_drop_the_date(self):
        y = np.array([[1.0, 2.0, 4.0, 8.0, 3.0], [1.0, 1.0, 1.0, 1.0, 1.0]])
        d = np.array([[0, 1, 0, 1, 1], [0, 0, 0, 0, 0]], float)     # date 1 has no D=1 cell
        c = np.array([[0, 0, 1, 1, 0], [0, 1, 0, 1, 0]], float)
        rows = {r["contrast"]: r for r in D.factorial_from(y, d, c, np.ones(y.shape, bool), 1, draws=50)}
        m00, m10, m01, m11 = 1.0, 2.5, 4.0, 8.0
        self.assertAlmostEqual(rows["interaction"]["estimate"], m11 - m10 - m01 + m00)
        self.assertAlmostEqual(rows["main_delivery"]["estimate"], ((m10 - m00) + (m11 - m01)) / 2)
        self.assertAlmostEqual(rows["main_compression"]["estimate"], ((m01 - m00) + (m11 - m10)) / 2)
        self.assertEqual(rows["interaction"]["dates_all_four_cells"], 1)
        self.assertEqual(rows["interaction"]["stock_days_d1c0"], 2)

    def test_unknown_flags_and_outside_rows_are_left_out(self):
        y = np.array([[1.0, 2.0, 4.0, 8.0, 100.0, 100.0]])
        d = np.array([[0, 1, 0, 1, np.nan, 1]])
        c = np.array([[0, 0, 1, 1, 1, 1]], float)
        within = np.array([[True, True, True, True, True, False]])
        r = D.factorial_from(y, d, c, within, 1, draws=20)
        self.assertAlmostEqual(r[2]["estimate"], 8 - 2 - 4 + 1)


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p, cls.tax = market(seed=3)
        cls.inp = prepared(cls.p, cls.tax)

    def test_events_are_fresh_turns_on_members(self):
        ev = D.events(self.inp)
        lead = np.asarray(self.inp.lead.state, dtype=object)
        t, i = np.nonzero(ev["fresh_leadership"])
        self.assertTrue(t.size > 0)
        self.assertTrue((lead[t, i] == "positive").all() and (lead[t - 1, i] == "not_positive").all())
        self.assertTrue(np.asarray(self.inp.uni.member, bool)[t, i].all())
        fr = np.asarray(self.inp.lanes.fresh, dtype=object) == "fresh"
        np.testing.assert_array_equal(ev["fresh_resilience"], fr & np.asarray(self.inp.uni.member, bool))

    def test_report_runs_and_factorial_is_adjusted(self):
        rows = D.early_discovery(self.inp, horizons=(20,), draws=200)
        kinds = {(r["test"], r["event"]) for r in rows}
        self.assertEqual(kinds, {("early_discovery", "fresh_resilience"), ("early_discovery", "fresh_leadership"),
                                 ("lead_time", "fresh_resilience")})
        lt = [r for r in rows if r["test"] == "lead_time"][0]
        self.assertTrue(0 <= lt["already_leader_share"] <= 1)
        for r in rows:
            if r["test"] == "early_discovery" and r["events"]:
                self.assertTrue(0 <= r["false_alarm_share"] <= 1)
        member = np.asarray(self.inp.uni.member, bool)
        rng = np.random.default_rng(2)
        sg = np.where(member, rng.normal(size=member.shape), np.nan)
        x = types.SimpleNamespace(delivery=types.SimpleNamespace(signed_sum=sg), cr_before=rng.random(member.shape),
                                  cr=None)
        fr = D.factorial(self.inp, x, horizons=(20,), draws=200)
        self.assertEqual([r["contrast"] for r in fr], list(D.CONTRASTS))
        self.assertTrue(all(r["compression_source"] == "cr_before" for r in fr))
        self.assertTrue(all(np.isnan(r["p"]) or r["p_adjusted"] >= r["p"] - 1e-12 for r in fr))
        self.assertEqual(D.factorial(self.inp, types.SimpleNamespace(delivery=None)), [])


if __name__ == "__main__":
    unittest.main()
