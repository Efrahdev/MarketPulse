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
