"""Plan step A3: futures-leg OI changes move as one (calculations/main_oi.leg_changes, used by MAIN and the chart).

The second audit (15 Dec 2026) found that a bar with one leg missing still printed a change, and that a rejected
print advanced one leg and left the other stale (the next bar showed +120 instead of +20)."""
import unittest

import numpy as np

from market_pulse.calculations.main_oi import leg_changes
from market_pulse.web.bar_store import oi_change
from market_pulse.web.market_view import combined_oi

TOTAL = 2000  # previous session's total OI: a leg move over 500 is a bad print


def run(bars, opening_total=TOTAL):
    """Changes for a session of bars, each a list of (close, first) per leg."""
    prior = {}
    return [leg_changes(prints, prior, opening_total) for prints in bars]


class LegChanges(unittest.TestCase):
    def test_both_legs_sum_their_changes(self):
        self.assertEqual(run([[(1000, 990), (1000, 995)], [(1010, 1001), (1030, 1002)]]), [15, 40])

    def test_first_bar_uses_its_own_first_print(self):
        self.assertEqual(run([[(1050, 1000), (980, 1000)]]), [30])

    def test_a_missing_leg_prints_no_change(self):
        out = run([[(1000, 1000), (1000, 1000)],
                   [(1100, 1100), (None, None)],        # leg 2 silent: no combined change
                   [(1100, 1100), (1040, 1040)],        # leg 2 restarts from its own first print
                   [(1110, 1101), (1050, 1041)]])
        self.assertEqual(out, [0, None, 0, 20])

    def test_a_bad_print_moves_no_leg(self):
        # The audit's case: a rejected +600 and a valid +100, then two +10 moves on each leg.
        out = run([[(1000, 1000), (1000, 1000)],
                   [(1600, 1600), (1100, 1100)],        # +600 > 2000 / 4: bad print
                   [(1610, 1610), (1110, 1110)],        # both legs restart from this bar's first print
                   [(1620, 1611), (1120, 1111)]])
        self.assertEqual(out, [0, None, 0, 20])

    def test_no_legs_or_all_silent(self):
        self.assertIsNone(leg_changes([], {}, TOTAL))
        self.assertIsNone(leg_changes([(None, None), (None, None)], {}, TOTAL))

    def test_bad_print_check_needs_a_previous_session(self):
        self.assertEqual(run([[(1000, 100), (1000, 1000)]], opening_total=0), [900])

    def test_chart_uses_the_same_rule(self):
        prior_a, prior_b = {}, {}
        rng = np.random.default_rng(11)
        for _ in range(300):
            prints = [(None, None) if rng.random() < 0.1 else (float(rng.integers(900, 1200)), float(rng.integers(900, 1200)))
                      for _ in range(2)]
            self.assertEqual(leg_changes(prints, prior_a, TOTAL), oi_change(prints, prior_b, TOTAL))


class DashboardParity(unittest.TestCase):
    """For every bar after the session's first whose legs printed in it and in the bar before (that bar accepted),
    the chart's change equals the dashboard's: combined OI now minus combined OI one bar earlier."""

    def test_random_sessions(self):
        rng = np.random.default_rng(7)
        checked = 0
        for _ in range(50):
            n = 25
            levels = np.cumsum(rng.integers(-30, 31, size=(n, 2)), axis=0) + 1000.0
            missing = rng.random((n, 2)) < 0.08
            closes = [[None if missing[t, j] else float(levels[t, j]) for j in range(2)] for t in range(n)]
            prior, chart = {}, []
            for t in range(n):
                chart.append(leg_changes([(c, c) for c in closes[t]], prior, TOTAL))
            for t in range(1, n):
                now, before = combined_oi(closes[t]), combined_oi(closes[t - 1])
                dashboard = now - before if now is not None and before is not None else None
                if dashboard is not None and chart[t - 1] is not None:
                    self.assertEqual(chart[t], dashboard, t)
                    checked += 1
                if now is None:
                    self.assertIsNone(chart[t])
        self.assertGreater(checked, 500)


class Rolls(unittest.TestCase):
    def test_a_new_session_or_contract_starts_from_its_first_print(self):
        # Each session (and each roll to new contracts) starts with an empty base, so yesterday's legs never
        # meet today's; OI is in shares, so a lot-size change does not move it.
        self.assertEqual(run([[(5000, 4990), (800, 790)]]), [20])


if __name__ == "__main__":
    unittest.main()
