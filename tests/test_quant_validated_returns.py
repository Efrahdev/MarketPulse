from unittest import TestCase
from datetime import date
import numpy as np

from market_pulse.intelligence import validated_returns as V


class ValidatedReturnAdapter(TestCase):

    def setUp(self):
        self.days = tuple(date(2026,11,d) for d in (6,8,9,10))
        self.analysis = (self.days[0],self.days[2],self.days[3])
        self.close = np.array([[100.],[110.],[105.],[115.5]])
        self.prev = np.array([[95.],[100.],[110.],[105.]])
        self.ok = np.ones_like(self.close,dtype=bool)

    def run_model(self, **changes):
        inputs = dict(
            exchange_sessions=self.days,
            sessions=self.analysis,
            symbols=("A",),
            close=self.close,
            previous=self.prev,
            quality_ok=self.ok,
            anchor_ok=self.ok
        )
        inputs.update(changes)
        return V.prepare(**inputs)

    def test_special_session_preserves_full_growth(self):
        r = self.run_model()

        np.testing.assert_allclose(
            r.analytical[:,0],[np.nan,0.05,0.1],
            atol=1e-14,equal_nan=True
        )

        self.assertAlmostEqual(
            r.official_session[1,0],105/110-1
        )

    def test_missing_special_session_is_not_flat(self):
        c = self.close.copy()
        c[1] = np.nan
        r = self.run_model(close=c)

        self.assertTrue(np.isnan(r.analytical[1,0]))
        self.assertAlmostEqual(r.analytical[2,0],0.1)

    def test_rejected_exchange_quality_invalidates_interval(self):
        q = self.ok.copy()
        q[1] = False

        r = self.run_model(quality_ok=q)

        self.assertTrue(np.isnan(r.analytical[1,0]))
        self.assertEqual(r.exchange_reason[1,0],"quality_rejected")

    def test_unreliable_prior_anchor(self):
        anchor = self.ok.copy()
        anchor[1] = False

        r = self.run_model(anchor_ok=anchor)

        self.assertEqual(r.exchange_reason[2,0],"prior_anchor_rejected")
        self.assertTrue(np.isnan(r.analytical[1,0]))

    def test_confirmed_adjustment_not_applied_twice(self):
        c = np.array([[100.],[50.],[55.],[60.5]])
        p = np.array([[95.],[50.],[50.],[55.]])
        factor = np.array([[np.nan],[0.5],[np.nan],[np.nan]])

        r = self.run_model(
            close=c,previous=p,confirmed_factor=factor
        )

        self.assertAlmostEqual(r.analytical[1,0],0.1)
        self.assertEqual(r.exchange_reason[1,0],"confirmed_adjustment")

        u = self.run_model(close=c,previous=p)

        self.assertTrue(np.isnan(u.analytical[1,0]))

    def test_index_and_stock_intervals_align(self):
        r = self.run_model(index_close={"X":[100,110,105,115.5]})

        np.testing.assert_allclose(
            r.analytical[:,0],r.index_analytical["X"],
            equal_nan=True
        )

        u = self.run_model(
            index_close={"X":[100,np.nan,105,115.5]}
        )

        self.assertTrue(np.isnan(u.index_analytical["X"][1]))

    def test_axes_fail_closed(self):
        with self.assertRaises(ValueError):
            self.run_model(symbols=("A","B"))
        with self.assertRaises(ValueError):
            self.run_model(sessions=self.analysis[::-1])
        with self.assertRaises(ValueError):
            self.run_model(exchange_sessions=self.days[::-1])
        with self.assertRaises(ValueError):
            self.run_model(quality_ok=self.ok.astype(int))

    def test_immutable_outputs_and_fingerprint(self):
        a = self.run_model()
        b = self.run_model()

        self.assertEqual(a.fingerprint,b.fingerprint)

        with self.assertRaises(ValueError):
            a.analytical[1,0] = 999

        q = self.ok.copy()
        q[1] = False

        self.assertNotEqual(
            a.fingerprint,self.run_model(quality_ok=q).fingerprint
        )

        self.assertNotEqual(
            a.fingerprint,
            self.run_model(source_context="different_source").fingerprint
        )

    def test_causal_prefix(self):
        full = self.run_model()

        cut = self.run_model(
            exchange_sessions=self.days[:3],
            sessions=self.analysis[:2],
            close=self.close[:3],
            previous=self.prev[:3],
            quality_ok=self.ok[:3],
            anchor_ok=self.ok[:3]
        )

        np.testing.assert_array_equal(
            full.analytical[:2],cut.analytical
        )

        np.testing.assert_array_equal(
            full.exchange_reason[:3],cut.exchange_reason
        )

    def test_research_requires_explicit_opt_in(self):
        with self.assertRaises(ValueError):
            V.load_research(None,None)
