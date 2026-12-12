"""Step 7: R+ supported H40, episode-averaged (thesis F10 gold cases plus an independent oracle)."""
import itertools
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
from market_pulse.rulebook import kernels  # noqa: E402
from market_pulse.rulebook.live import resilience as R  # noqa: E402

W = R.WINDOW


def window(pattern, zs=None, before=0, loss=None):
    """Build a 40-row window from a string: '.' non-stress, 'L' expected-loss stress, 'n' stress, non-loss."""
    pattern = pattern.ljust(W, ".")
    ev = np.array([0 if c == "." else 1 for c in pattern], np.int8)
    el = np.array([-1 if c == "." else (1 if c == "L" else 0) for c in pattern], np.int8)
    z = np.full(W, np.nan)
    it = iter(zs or [])
    for i, c in enumerate(pattern):
        if c == "L":
            z[i] = next(it)
    sc = np.full(W, 0.01)
    return ev, el, z, sc, before


class Gold(unittest.TestCase):
    def test_episode_average_is_not_the_pooled_day_average(self):
        out = R.score_window(*window(".LLLL.L.L.L.L.", [-1, -1, -1, -1, 1, 1, 1, 1]))
        self.assertEqual(out.status, "supported")
        self.assertAlmostEqual(out.score, 0.6, places=12)
        self.assertEqual(out.episodes, 5)
        self.assertEqual(out.loss_days, 8)

    def test_non_loss_day_needs_no_z(self):
        ev, el, z, sc, b = window(".LnL.L.L.L.L.", [-1, 5, 1, 1, 1, 1])
        out = R.score_window(ev, el, z, sc, b)
        self.assertEqual(out.status, "supported")
        self.assertAlmostEqual(out.score, (2 + 4) / 5, places=12)

    def test_missing_loss_z_in_an_unfinished_run_makes_evidence_incomplete(self):
        ev, el, z, sc, b = window(".L.L.L.L.L." + "." * 28 + "L", [1, 1, 1, 1, 1, 1])
        z[-1] = np.nan
        self.assertEqual(R.score_window(ev, el, z, sc, b).status, "incomplete_evidence")

    def test_scale_below_twenty_bp_is_not_reliable_and_exactly_twenty_is(self):
        ev, el, z, sc, b = window(".L.L.L.L.L.", [1] * 5)
        sc[1] = 0.0019999
        self.assertEqual(R.score_window(ev, el, z, sc, b).status, "incomplete_evidence")
        sc[1] = 0.002
        self.assertEqual(R.score_window(ev, el, z, sc, b).status, "supported")

    def test_four_episodes_give_a_diagnostic_only(self):
        out = R.score_window(*window(".L.L.L.L.", [1, 2, 3, 4]))
        self.assertEqual(out.status, "insufficient_episodes")
        self.assertAlmostEqual(out.diagnostic, 2.5)
        self.assertTrue(math.isnan(out.score))

    def test_opening_boundary_may_be_outside_the_window(self):
        out = R.score_window(*window("L.L.L.L.L.", [1] * 5, before=0))
        self.assertEqual(out.episodes, 5)
        out = R.score_window(*window("L.L.L.L.L.", [1] * 5, before=-1))
        self.assertEqual(out.episodes, 4)

    def test_run_still_open_at_the_evening_is_not_completed(self):
        out = R.score_window(*window(".L.L.L.L." + "." * 30 + "L", [1, 1, 1, 1, 1]))
        self.assertEqual(out.episodes, 4)

    def test_unknown_stress_state_anywhere_is_incomplete(self):
        ev, el, z, sc, b = window(".L.L.L.L.L.", [1] * 5)
        ev[30] = -1
        self.assertEqual(R.score_window(ev, el, z, sc, b).status, "incomplete_evidence")

    def test_episode_with_no_loss_day_does_not_count(self):
        out = R.score_window(*window(".nn.L.L.L.L.L.", [1] * 5))
        self.assertEqual(out.episodes, 5)


def oracle(ev, el, z, sc, before):
    """Independent version: runs via itertools.groupby over (index, state) with explicit boundaries."""
    if any(e < 0 for e in ev):
        return ("incomplete_evidence", None)
    for e, l, zz, s in zip(ev, el, z, sc):
        if e == 1 and l < 0:
            return ("incomplete_evidence", None)
        if e == 1 and l == 1 and not (np.isfinite(zz) and s >= 0.002 * (1 - 1e-12)):
            return ("incomplete_evidence", None)
    means, k = [], 0
    for key, grp in itertools.groupby(range(len(ev)), key=lambda i: ev[i] == 1):
        idx = list(grp)
        if not key:
            continue
        a, b = idx[0], idx[-1]
        left = ev[a - 1] if a else before
        right = ev[b + 1] if b + 1 < len(ev) else None
        if left == 0 and right == 0:
            vals = [z[i] for i in idx if el[i] == 1]
            if vals:
                means.append(sum(vals) / len(vals))
    if len(means) < 5:
        return ("insufficient_episodes", None)
    return ("supported", sum(means) / len(means))


class Oracle(unittest.TestCase):
    def test_random_windows_agree(self):
        rng = np.random.default_rng(2026)
        for case in range(600):
            ev = (rng.random(W) < 0.3).astype(np.int8)
            if case % 7 == 0:
                ev[rng.integers(W)] = -1
            el = np.where(ev == 1, (rng.random(W) < 0.7).astype(np.int8), -1).astype(np.int8)
            if case % 11 == 0:
                el[np.flatnonzero(ev == 1)[:1]] = -1
            z = rng.normal(0, 1, W)
            z[(el != 1) & (rng.random(W) < 0.5)] = np.nan
            sc = np.where(rng.random(W) < 0.97, 0.01, 0.001)
            before = int(rng.choice([-1, 0, 1]))
            got = R.score_window(ev, el, z, sc, before)
            want = oracle(ev, el, z, sc, before)
            self.assertEqual(got.status, want[0], case)
            if want[1] is not None:
                self.assertAlmostEqual(got.score, want[1], places=12, msg=case)


class OnKernels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        close, tax = factor_market(300, seed=5)
        days = weekdays(date(2023, 6, 1), 300)
        cls.tax = tax
        cls.panel = synthetic_panel(days, tuple(tax), close)
        cls.out = kernels.run(cls.panel, kernels.assumed_reference(cls.panel, members=tax, classification=tax))
        cls.h40 = R.measure(cls.out)

    def test_supported_states_appear_after_warmup(self):
        self.assertTrue(np.isin(self.h40.state[:189], ("unknown", "ineligible")).all())
        known = np.isin(self.h40.state[-60:], (R.POSITIVE, R.NOT_POSITIVE))
        self.assertTrue(known.any())
        self.assertTrue((self.h40.episodes[-60:][known] >= 5).all())

    def test_rows_option_matches_full(self):
        part = R.measure(self.out, rows=[299])
        np.testing.assert_array_equal(part.state[299], self.h40.state[299])
        np.testing.assert_allclose(part.score[299], self.h40.score[299], equal_nan=True)

    def test_later_rows_never_change_earlier_scores(self):
        t = 270
        p = synthetic_panel(list(self.panel.sessions[:t + 1]), self.panel.ids, self.panel.raw["close"][:t + 1])
        short = R.measure(kernels.run(p, kernels.assumed_reference(p, members=self.tax, classification=self.tax)),
                          rows=range(t - 10, t + 1))
        np.testing.assert_allclose(short.score[t - 10:], self.h40.score[t - 10:t + 1], equal_nan=True)
        np.testing.assert_array_equal(short.state[t - 10:], self.h40.state[t - 10:t + 1])


if __name__ == "__main__":
    unittest.main()
