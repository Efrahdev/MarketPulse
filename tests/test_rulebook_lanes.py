"""Step 8: lanes, never-bought states, fresh or persistent, ranked list, C05 categories."""
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from rulebook_fixtures import factor_market, synthetic_panel, weekdays  # noqa: E402
from market_pulse.rulebook import kernels  # noqa: E402
from market_pulse.rulebook.live import lanes, leadership as L, resilience as R  # noqa: E402

P, N_, U, I = "positive", "not_positive", "unknown", "ineligible"


class Categories(unittest.TestCase):
    def test_every_combination(self):
        l = np.array([[P, P, P, N_, N_, N_, U, U, U, I]], dtype=object)
        r = np.array([[P, N_, U, P, N_, U, P, N_, U, I]], dtype=object)
        cat = lanes.category(l, r)
        self.assertEqual(list(cat[0]), ["both_positive", "l_only", "l_positive_r_unknown", "r_only", "neither",
                                        "otherwise_unavailable", "r_positive_l_unknown", "otherwise_unavailable",
                                        "otherwise_unavailable", "ineligible"])
        self.assertEqual(list(lanes.lane(cat)[0]), ["A", "L+R-", "L+R?", "B", "neither", None, "C", None, None,
                                                    None])

    def test_c05_targets_add_up_to_the_panel(self):
        self.assertEqual(sum(lanes.C05_PANEL.values()), 229 * 220)
        self.assertEqual(sum(lanes.C05_LATEST.values()), 220)
        self.assertEqual(lanes.C05_PANEL["both_positive"] + lanes.C05_PANEL["r_only"]
                         + lanes.C05_PANEL["l_only"] + lanes.C05_PANEL["neither"], 6436)

    def test_reconcile_reports_only_differences(self):
        found = dict(lanes.C05_LATEST, neither=75, ineligible=1)
        self.assertEqual(lanes.reconcile(found, lanes.C05_LATEST), {"neither": (75, 74, 1), "ineligible": (1, 2, -1)})


class Freshness(unittest.TestCase):
    def test_fresh_needs_a_known_non_positive_yesterday(self):
        r = np.array([[N_], [P], [P], [U], [P], [I], [P]], dtype=object)
        self.assertEqual(list(lanes.freshness(r)[:, 0]),
                         [None, "fresh", "persistent", None, "from_unknown", None, "from_unknown"])


class Ranking(unittest.TestCase):
    def test_h40_score_then_traded_value_then_id(self):
        lane = np.array([["A", "C", "B", "L+R-", "B"]], dtype=object)
        fresh = np.array([["fresh", None, "persistent", None, "fresh"]], dtype=object)
        lan = lanes.Lanes(None, lane, fresh)
        r = SimpleNamespace(score=np.array([[0.5, 0.9, 0.5, 2.0, 0.5]]), episodes=np.array([[5, 6, 7, 8, 9]]))
        mtv = np.array([[3e8, 1e8, 3e8, 9e9, 4e8]])
        ids = ("a", "b", "c", "d", "e")
        sym = np.array([["A", "B", "C", "D", "E"]], dtype=object)
        out = lanes.ranked(lan, r, 0, ids, sym, mtv)
        self.assertEqual([c.security_id for c in out], ["b", "e", "a", "c"])   # d is never bought
        self.assertEqual([c.rank for c in out], [1, 2, 3, 4])


class OnKernels(unittest.TestCase):
    def test_lanes_from_a_run_and_counts_cover_every_cell(self):
        close, tax = factor_market(300, seed=5)
        p = synthetic_panel(weekdays(date(2023, 6, 1), 300), tuple(tax), close)
        k = kernels.run(p, kernels.assumed_reference(p, members=tax, classification=tax))
        l, r = L.measure(k), R.measure(k)
        lan = lanes.classify(l, r)
        c = lanes.counts(lan.category)
        self.assertEqual(sum(c.values()), 300 * len(tax))
        self.assertGreater(c["both_positive"], 0)
        out = lanes.ranked(lan, r, 299, p.ids, p.symbol, k.median_traded_value)
        self.assertTrue(all(c.lane in ("A", "B", "C") for c in out))
        scores = [c.h40_score for c in out]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertTrue(all(s > 0 for s in scores))


if __name__ == "__main__":
    unittest.main()
