"""Step 19: absorption proxy. Hand toy, no division by the price change, look-ahead."""
import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_rulebook_structure import flat, make, random_bars  # noqa: E402
from market_pulse.rulebook.lenses import absorption as A  # noqa: E402


class Toy(unittest.TestCase):
    def test_hand_case(self):
        T = 81
        o, h, l, c = flat(T)
        p = make(o, h, l, c)
        r = np.zeros((T, 1))
        r[0:60:2], r[1:60:2] = 0.01, -0.01                  # typical day: MAD of +/-1% = 1% x 1.4826
        r[60:] = 0.005                                       # half a percent: under one typical day? 0.005/0.014826
        import dataclasses
        p = dataclasses.replace(p, ret=r)
        sur = np.full((T, 1), 0.2)
        sur[70] = -0.1                                      # one day with less delivery than expected
        z = np.full((T, 1), 0.3)
        a = A.measure(p, SimpleNamespace(surprise=sur), z)
        self.assertAlmostEqual(a.a3[60, 0], 0.005 / (1.4826 * 0.01))
        self.assertEqual(a.day[70, 0], 0.0)
        self.assertEqual(a.a20[79, 0], 19.0)                 # rows 60..79, all but row 70
        self.assertTrue(np.isnan(a.a20[78, 0]))             # a window reaching before row 60 lacks a3

    def test_nothing_divides_by_the_price_change(self):
        src = (ROOT / "src/market_pulse/rulebook/lenses/absorption.py").read_text()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                right = ast.unparse(node.right)
                self.assertNotRegex(right, r"\br\b|ret|close|change", right)


class LookAhead(unittest.TestCase):
    def test_rows_after_t_do_not_change_t(self):
        o, h, l, c, v, pc = random_bars(T=200)
        rng = np.random.default_rng(3)
        sur, z = rng.normal(0, 1, c.shape), rng.normal(0, 1, c.shape)
        base = A.measure(make(o, h, l, c, v, prev=pc), SimpleNamespace(surprise=sur), z)
        for t in (90, 150):
            xs = [x.copy() for x in (o, h, l, c, v, pc)]
            for x in xs:
                x[t + 1:] *= 0.6
            s2, z2 = sur.copy(), z.copy()
            s2[t + 1:], z2[t + 1:] = 9.0, -9.0
            out = A.measure(make(*xs[:5], prev=xs[5]), SimpleNamespace(surprise=s2), z2)
            for name in base.__dataclass_fields__:
                np.testing.assert_array_equal(getattr(out, name)[:t + 1], getattr(base, name)[:t + 1], err_msg=name)


if __name__ == "__main__":
    unittest.main()


class Displacement(unittest.TestCase):
    """Fix 2 (outside review): gap, move, range and the conditional displacement residual."""

    def test_rolling_ols_matches_a_direct_fit(self):
        rng = np.random.default_rng(5)
        T, N = 140, 2
        x1, x2 = rng.normal(0, 1, (T, N)), rng.normal(0, 1, (T, N))
        y = 1.0 + 0.5 * x1 - 0.3 * x2 + rng.normal(0, 0.2, (T, N))
        y[100, 1] = np.nan
        d, s = A.displacement_residual(y, [x1, x2])
        for t, j in ((60, 0), (99, 1), (139, 0)):
            Xw = np.column_stack([np.ones(60), x1[t - 60:t, j], x2[t - 60:t, j]])
            beta, *_ = np.linalg.lstsq(Xw, y[t - 60:t, j], rcond=None)
            sd = np.sqrt(np.sum((y[t - 60:t, j] - Xw @ beta) ** 2) / (60 - 3))
            fit = np.array([1.0, x1[t, j], x2[t, j]]) @ beta
            self.assertAlmostEqual(s[t, j], sd, places=9)
            self.assertAlmostEqual(d[t, j], (fit - y[t, j]) / sd, places=8)
        self.assertTrue(np.isnan(d[59, 0]))                  # needs 60 rows before t
        self.assertTrue(np.isnan(d[100, 1]) and np.isnan(d[130, 1]))   # row 100 unknown, then inside every window

    def test_a_day_that_gaps_and_gives_it_back_is_not_restrained(self):
        o, h, l, c, v, pc = random_bars(T=200, N=1)
        t = 150
        o[t], h[t], l[t], c[t] = pc[t] * 1.05, pc[t] * 1.055, pc[t] * 0.999, pc[t] * 1.0005
        rng = np.random.default_rng(1)
        a = A.measure(make(o, h, l, c, v, prev=pc), SimpleNamespace(surprise=np.full(c.shape, 0.2)),
                      rng.normal(0, 1, c.shape))
        self.assertLess(a.a3[t, 0], 1.0)                    # close to close says "a small move" (A20's view)
        self.assertAlmostEqual(a.gap[t, 0], np.log(1.05))
        self.assertAlmostEqual(a.gap[t, 0] + a.move[t, 0], a.logret[t, 0])
        self.assertGreater(a.z_gap[t, 0], 3.0)
        self.assertLess(a.d[t, 0], -1.0)                    # more displacement than expected: the lowest D around it
        self.assertEqual(np.nanargmin(a.d[125:176, 0]) + 125, t)
        self.assertIn("no Nifty 500 series", a.d_notes[0])

    def test_a_locked_day_has_no_displacement_measure(self):
        o, h, l, c, v, pc = random_bars(T=120, N=1)
        o[100] = h[100] = l[100] = c[100] = pc[100]
        a = A.measure(make(o, h, l, c, v, prev=pc), SimpleNamespace(surprise=np.zeros(c.shape)), np.zeros(c.shape))
        self.assertTrue(np.isnan(a.d[100, 0]))

    def test_a_regressor_without_variation_is_dropped(self):
        rng = np.random.default_rng(6)
        T, N = 120, 1
        x1, x2 = rng.normal(0, 1, (T, N)), np.zeros((T, N))
        y = 2.0 + 0.4 * x1 + rng.normal(0, 0.1, (T, N))
        x2[90] = 1.0                                         # row 90 lies outside the span of rows 30..89
        d, s = A.displacement_residual(y, [x1, x2])
        t = 80
        Xw = np.column_stack([np.ones(60), x1[t - 60:t, 0]])
        beta, *_ = np.linalg.lstsq(Xw, y[t - 60:t, 0], rcond=None)
        sd = np.sqrt(np.sum((y[t - 60:t, 0] - Xw @ beta) ** 2) / (60 - 2))
        self.assertAlmostEqual(d[t, 0], (np.array([1.0, x1[t, 0]]) @ beta - y[t, 0]) / sd, places=7)
        self.assertTrue(np.isnan(d[90, 0]))
