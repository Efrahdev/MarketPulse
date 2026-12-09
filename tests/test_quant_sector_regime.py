"""Independent Phase 2 research mathematics tests."""
from unittest import TestCase
import numpy as np
from market_pulse.intelligence import sector_regime as S


class SectorRegime(TestCase):
    def setUp(self):
        rng = np.random.default_rng(532)
        self.r = rng.normal(0.0005, 0.01, (180, 6))
        self.r[0] = np.nan
        self.e = np.ones_like(self.r, dtype=bool)
        self.m = np.zeros((180, 2, 6), dtype=bool)
        self.m[:, 0, :3] = True
        self.m[:, 1, 3:] = True
        self.p = S.Parameters()

    def run_model(self):
        return S.compute(self.r, self.e, self.m, params=self.p)

    def test_benchmark_matches_scalar_oracle(self):
        a = self.run_model()
        for t in range(1, 180):
            self.assertAlmostEqual(a['market_return'][t], sum(self.r[t])/6)
            for g in range(2):
                self.assertAlmostEqual(a['group_return'][t,g], sum(self.r[t,3*g:3*g+3])/3)

    def test_strength_matches_compounded_growth_ratio(self):
        a = self.run_model()
        for h in (5,20,60):
            x = np.prod(1+a['group_return'][-h:],axis=0)
            y = np.prod(1+a['market_return'][-h:])
            np.testing.assert_allclose(a[f'rs_{h}'][-1], np.log(x/y), atol=1e-14)

    def test_acceleration_independent_windows(self):
        a = self.run_model()
        d = a['daily_relative_log']
        np.testing.assert_allclose(a['acceleration'][-1], d[-5:].mean(0)-d[-10:-5].mean(0),atol=1e-14)
        np.testing.assert_allclose(a['acceleration_prior_sd'][-1], a['acceleration'][-70:-10].std(0,ddof=1))

    def test_prior_volatility_excludes_target(self):
        a = self.run_model()
        d = a['daily_relative_log']
        np.testing.assert_allclose(a['prior_vol_20'][-1], d[-80:-20].std(0,ddof=1))

    def test_strict_missing_rejects_reweighted_return(self):
        self.r[100,0] = np.nan
        a = self.run_model()
        self.assertAlmostEqual(a['group_coverage'][100,0],2/3)
        self.assertTrue(np.isfinite(a['raw_group_return'][100,0]))
        self.assertTrue(np.isnan(a['group_return'][100,0]))
        self.assertTrue(np.isnan(a['market_return'][100]))
        self.assertTrue(np.isnan(a['rs_5'][104]).all())
        self.assertTrue(np.isfinite(a['rs_5'][105]).all())

    def test_membership_is_prior_for_benchmark(self):
        self.m[100:,0,0] = False
        self.m[100:,1,0] = True
        a = self.run_model()
        self.assertEqual(a['group_expected'][100,0],3)
        self.assertEqual(a['group_expected'][101,0],2)
        self.assertTrue(np.isnan(a['group_return'][101,0]))
        self.assertEqual(a['breadth_expected_5'][100,0],2)

    def test_breadth_scalar_oracle(self):
        a = self.run_model()
        stock = np.log(np.prod(1+self.r[-5:],axis=0)/np.prod(1+a['market_return'][-5:]))
        np.testing.assert_allclose(a['breadth_5'][-1],[(stock[:3]>0).mean(),(stock[3:]>0).mean()])

    def test_fixed_cohort_excludes_leaver_and_joiner(self):
        self.m[175:,0,0]=False
        self.m[175:,1,0]=True
        self.p = S.Parameters(min_group=2)
        a = self.run_model()
        self.assertEqual(a['breadth_change_cohort_n'][-1,0],2)
        self.assertEqual(a['breadth_change_cohort_n'][-1,1],3)
        market=a['market_return']
        old=np.log(np.prod(1+self.r[-10:-5,1:3],axis=0)/np.prod(1+market[-10:-5]))
        new=np.log(np.prod(1+self.r[-5:,1:3],axis=0)/np.prod(1+market[-5:]))
        self.assertAlmostEqual(a['breadth_change_5'][-1,0],(new>0).mean()-(old>0).mean())

    def test_prefix_invariance_all_fields(self):
        full=self.run_model()
        for stop in (1, 4, 20, 80, 125, 160):
            cut=S.compute(self.r[:stop],self.e[:stop],self.m[:stop],params=self.p)
            for key, value in cut.items():
                if value.dtype.kind=='U':
                    np.testing.assert_array_equal(value,full[key][:stop],err_msg=key)
                else:
                    np.testing.assert_allclose(value,full[key][:stop],equal_nan=True,err_msg=key)

    def test_classification_boundaries(self):
        s,_=S.classify([-1,1,1,-1,.5,np.nan,1,1], [1,1,-1,-1,1,1,1,1], [.6,.6,.4,.4,.7,.7,np.nan,.4],self.p)
        np.testing.assert_array_equal(s,['emerging','leading','weakening','lagging','neutral','unavailable','leading','leading'])
        _,c=S.classify([-1,1,1,-1,.5,np.nan,1,1],[1,1,-1,-1,1,1,1,1],[.6,.6,.4,.4,.7,.7,np.nan,.4],self.p)
        np.testing.assert_array_equal(c,['confirmed','confirmed','confirmed','confirmed','not_applicable','unavailable','unavailable','contradicted'])

    def test_zero_volatility_is_unavailable(self):
        self.r[1:]=0
        a=self.run_model()
        self.assertTrue(np.isnan(a['strength_20']).all())
        self.assertTrue((a['regime']=='unavailable').all())

    def test_reject_invalid_input(self):
        with self.assertRaises(ValueError): S.compute(self.r,self.e,self.m,provisional=True)
        with self.assertRaises(ValueError): S.compute(self.r,self.e.astype(int),self.m)
        self.m[:,1,0]=True
        with self.assertRaises(ValueError): self.run_model()

    def test_empty_and_no_groups(self):
        a=S.compute(self.r[:0], self.e[:0], self.m[:0])
        self.assertEqual(a['rs_20'].shape,(0,2))
        a=S.compute(self.r,self.e,self.m[:,:0])
        self.assertEqual(a['rs_20'].shape,(180,0))

    def test_partial_coverage_is_explicit_opt_in(self):
        self.r[100,0] = np.nan
        self.p = S.Parameters(min_group=2, benchmark_coverage=2/3)
        a = self.run_model()
        self.assertAlmostEqual(a['group_return'][100,0], self.r[100,1:3].mean())
        self.assertAlmostEqual(a['market_return'][100], self.r[100,1:].mean())
        self.assertEqual(a['group_observed'][100,0],2)

    def test_invalid_accepted_return_fails(self):
        for value in (-1., np.inf, -np.inf):
            self.r[10,0] = value
            with self.assertRaises(ValueError): self.run_model()

    def test_reentry_needs_fresh_stock_history(self):
        self.e[170:175,0] = False
        a = self.run_model()
        self.assertEqual(a['breadth_expected_5'][175,0],3)
        self.assertEqual(a['breadth_observed_5'][175,0],2)
        self.assertTrue(np.isnan(a['breadth_5'][175,0]))

    def test_invalid_parameters_fail(self):
        for kwargs in ({'history': True}, {'benchmark_coverage':0}, {'breadth_low':.6}, {'strength_deadband':0}):
            with self.assertRaises(ValueError): S.Parameters(**kwargs)
