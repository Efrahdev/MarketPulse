"""Independent synthetic checks for the Phase 4B research kernel."""
import unittest
from types import SimpleNamespace
import numpy as np
from market_pulse.intelligence.conditional_return import compute


def fixture():
    rng = np.random.default_rng(81)
    m = rng.normal(0, .01, (110, 2))
    p = .5 * m + rng.normal(0, .01, m.shape)
    r = .001 + .4*m + .8*p
    e = np.ones(r.shape, dtype=bool)
    e[0] = False
    current = np.ones_like(e)
    m[0] = p[0] = r[0] = np.nan
    d = dict(interval_eligible=e, eligible=current,
             interval_provenance=np.array(["unknown"] + ["assumed"]*109),
             market=SimpleNamespace(benchmark=m, identity=np.where(e, "market:tracked-loo", "")),
             peer=SimpleNamespace(benchmark=p, identity=np.where(e, "industry:a|sector:b", "")))
    return r, d


class TestConditional(unittest.TestCase):
    def test_exact_fit(self):
        r,d = fixture()
        o = compute(r,d)
        self.assertTrue(np.isnan(o["residual"][:91]).all())
        np.testing.assert_allclose(o["residual"][91:], 0, atol=1e-14)
        np.testing.assert_allclose(o["beta_market"][91:], .4, atol=1e-12)
        np.testing.assert_allclose(o["beta_peer"][91:], .8, atol=1e-12)

    def test_current_and_future_target(self):
        r,d = fixture()
        a = compute(r,d)
        r[100:] += .02
        b = compute(r,d)
        for k in ("alpha", "beta_market", "beta_peer", "expected"):
            np.testing.assert_array_equal(a[k][:101], b[k][:101])
        np.testing.assert_allclose(b["residual"][100], .02, atol=1e-14)

    def test_fit_without_current_data(self):
        r,d = fixture()
        r[100,0] = np.nan
        d["peer"].benchmark[100,1] = np.nan
        o = compute(r,d)
        self.assertTrue((o["fit_status"][100] == 6).all())
        self.assertTrue(np.isfinite(o["expected"][100,0]))
        self.assertTrue(np.isnan(o["expected"][100,1]))
        self.assertTrue(np.isnan(o["residual"][100]).all())

    def test_missing_sample(self):
        r,d = fixture()
        r[10,0] = np.nan
        r[10:12,1] = np.nan
        o = compute(r,d)
        np.testing.assert_array_equal(o["training_observations"][95], [89,88])
        np.testing.assert_array_equal(o["fit_status"][95], [6,3])

    def test_identity_and_selection(self):
        r,d = fixture()
        d["peer"].identity[100:,0] = "sector:b"
        d["eligible"][-1,1] = False
        o = compute(r,d)
        self.assertTrue((o["fit_status"][100:,0] == 2).all())
        self.assertTrue(np.isfinite(o["residual"][-1,1]))
        self.assertFalse(o["selectable"][-1,1])

    def test_singular_and_condition(self):
        r,d = fixture()
        m,p = d["market"].benchmark,d["peer"].benchmark
        p[1:,0] = m[1:,0]
        p[1:,1] = m[1:,1] + .001*p[1:,1]
        o = compute(r,d)
        np.testing.assert_array_equal(o["fit_status"][100], [4,5])

    def test_defensive_vs_resilient(self):
        r,d = fixture()
        m,p = d["market"].benchmark,d["peer"].benchmark
        r[1:,0] = .85*p[1:,0]
        r[1:,1] = 0
        m[100] = p[100] = -.02
        r[100] = 0
        o = compute(r,d)
        np.testing.assert_allclose(o["residual"][100], [.017,0], atol=1e-14)


if __name__ == "__main__":
    unittest.main()
