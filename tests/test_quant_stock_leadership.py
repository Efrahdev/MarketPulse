"""Independent synthetic acceptance for Phase 3B, not a historical replay."""
import math
from unittest import TestCase
import numpy as np
from market_pulse.intelligence import stock_leadership as S
from market_pulse.intelligence.temporal_groups import TemporalGroups


def group(level, m):
    ids = tuple(f'{level}:{i}' for i in range(m.shape[1]))
    return TemporalGroups(level, ids, ids, m, tuple({} for _ in m))


class StockLeadership(TestCase):
    def setUp(self):
        self.r = np.random.default_rng(901).normal(.001, .02, (85, 12))
        self.r[0] = np.nan
        self.e = np.ones_like(self.r, dtype=bool)
        self.i = np.zeros((85, 3, 12), bool)
        self.s = np.zeros((85, 2, 12), bool)
        self.i[:, 0, :4] = True
        self.i[:, 1, 4:7] = True
        self.i[:, 2, 7:] = True
        self.s[:, 0, :7] = True
        self.s[:, 1, 7:] = True

    def run_model(self, stop=None):
        stop = len(self.r) if stop is None else stop
        return S.compute(self.r[:stop], self.e[:stop], group('industry', self.i[:stop]),
                         group('sector', self.s[:stop]), provenance=['assumed']*stop)

    def test_scalar_all_levels(self):
        a = self.run_model()
        for t in range(1, len(self.r)):
            for j in range(12):
                for level, m in [('market', None), ('sector', self.s), ('industry', self.i)]:
                    ids = [k for k in range(12) if k != j and self.e[t-1,k] and
                           (m is None or np.any(m[t-1,:,j] & m[t-1,:,k]))]
                    o = a[level]
                    self.assertEqual(o.intended[t,j], len(ids))
                    self.assertEqual(o.observed[t,j], len(ids))
                    if len(ids) < 3:
                        self.assertTrue(np.isnan(o.benchmark[t,j]))
                    else:
                        ref = math.fsum(self.r[t,k] for k in ids)/len(ids)
                        self.assertAlmostEqual(o.benchmark[t,j], ref, places=14)
                        self.assertAlmostEqual(o.relative_log[t,j], math.log1p(self.r[t,j])-math.log1p(ref), places=14)

    def test_self_exclusion_exact_even_with_missing_target(self):
        a = self.run_model()
        self.r[10,0] = 1000000.0
        b = self.run_model()
        self.r[10,0] = np.nan
        c = self.run_model()
        for level in ('market','sector','industry','peer'):
            self.assertEqual(a[level].benchmark[10,0], b[level].benchmark[10,0])
            self.assertEqual(a[level].benchmark[10,0], c[level].benchmark[10,0])
            self.assertTrue(np.isnan(c[level].relative_log[10,0]))

    def test_missing_peer_cannot_trigger_fallback(self):
        self.r[20,1] = np.nan
        a = self.run_model()
        self.assertEqual(a['peer_level'][20,0], 'industry')
        self.assertEqual(a['peer'].coverage[20,0], 2/3)
        self.assertTrue(np.isnan(a['peer'].benchmark[20,0]))
        self.assertTrue(np.isnan(a['peer'].horizon_log[5][24,0]))
        self.assertTrue(np.isfinite(a['peer'].horizon_log[5][25,0]))
        self.assertTrue(np.isnan(a['tracked_market_return'][20]))

    def test_structural_fallback_and_no_market_substitution(self):
        a = self.run_model()
        self.assertEqual(a['peer_level'][5,4], 'sector')
        self.assertEqual(a['fallback_reason'][5,4], 'industry_too_small')
        self.e[:, :4] = False
        a = self.run_model()
        self.assertEqual(a['peer_level'][5,4], 'unavailable')
        self.assertTrue(np.isfinite(a['market'].benchmark[5,4]))
        self.assertTrue(np.isnan(a['peer'].benchmark[5,4]))

    def test_unknown_industry_is_explicit(self):
        self.i[:,:,0] = False
        a = self.run_model()
        self.assertEqual(a['fallback_reason'][5,0], 'industry_unknown')
        self.assertEqual(a['peer_level'][5,0], 'sector')

    def test_prior_membership_and_identity_transition(self):
        self.i[40:,0,0] = False
        self.i[40:,1,0] = True
        a = self.run_model()
        self.assertEqual(a['peer'].identity[40,0], 'industry:0|sector:0')
        self.assertEqual(a['peer'].identity[41,0], 'industry:1|sector:0')
        self.assertTrue(np.isnan(a['peer'].horizon_log[5][44,0]))
        self.assertTrue(np.isfinite(a['peer'].horizon_log[5][45,0]))

    def test_parent_change_breaks_identity(self):
        self.s[40:,0,:4] = False
        self.s[40:,1,:4] = True
        a = self.run_model()
        self.assertEqual(a['industry'].identity[41,0], 'industry:0|sector:1')
        self.assertTrue(np.isnan(a['industry'].horizon_log[5][44,0]))

    def test_horizon_compounding_and_decomposition(self):
        a = self.run_model()
        for h in S.HORIZONS:
            for j in (0,7):
                p = a['peer']
                self.assertAlmostEqual(p.horizon_log[h][-1,j], math.log(
                    math.prod(1+self.r[-h:,j])/math.prod(1+p.benchmark[-h:,j])), places=14)
                m,s,g = (a[k].benchmark[-h:,j] for k in ('market','sector','industry'))
                terms = np.log1p(m) + (np.log1p(s)-np.log1p(m)) + (np.log1p(g)-np.log1p(s)) + p.relative_log[-h:,j]
                self.assertAlmostEqual(float(terms.sum()), a['absolute_horizon_log'][h][-1,j], places=14)

    def test_prefix_invariance(self):
        full = self.run_model()
        for stop in (1,2,6,20,41,60,84):
            cut = self.run_model(stop)
            for level in ('market','sector','industry','peer'):
                for key in ('identity','intended','observed','coverage','benchmark','relative_log'):
                    np.testing.assert_array_equal(getattr(cut[level],key),getattr(full[level],key)[:stop])
                for h in S.HORIZONS:
                    np.testing.assert_array_equal(cut[level].horizon_log[h], full[level].horizon_log[h][:stop])

    def test_invalid_taxonomy_rejected(self):
        self.s[:,0,7] = True
        with self.assertRaises(ValueError): self.run_model()

    def test_ineligible_target_does_not_rank(self):
        self.e[10,0] = False
        a = self.run_model()
        self.assertTrue(np.isfinite(a['peer'].relative_log[10,0]))
        self.assertTrue(np.isnan(a['peer'].relative_log[11,0]))
        self.assertEqual(a['fallback_reason'][11,0],'ineligible')

    def test_empty_industry_axis(self):
        self.i = np.zeros((85,0,12),bool)
        a = self.run_model()
        self.assertEqual(a['peer_level'][5,0],'sector')
        self.assertTrue(np.isnan(a['industry'].benchmark).all())

    def test_inclusive_market_reconciles_with_phase2(self):
        from market_pulse.intelligence import sector_regime
        self.r[10,0] = np.nan
        a = self.run_model()
        b = sector_regime.compute(self.r,self.e,self.s)
        np.testing.assert_array_equal(a['tracked_market_return'],b['market_return'])
        self.assertTrue(np.isfinite(a['market'].benchmark[10,0]))
        self.assertTrue(np.isnan(a['tracked_market_relative_log'][10]).all())

    def test_provenance_shift_and_invalid_inputs(self):
        p = ['assumed']*40+['verified']*45
        args = (self.r,self.e,group('industry',self.i),group('sector',self.s))
        a = S.compute(*args,provenance=p)
        self.assertEqual(a['interval_provenance'][40],'assumed')
        self.assertEqual(a['interval_provenance'][41],'verified')
        with self.assertRaises(ValueError): S.compute(*args,provenance=p,provisional=True)
        with self.assertRaises(ValueError): S.compute(*args,provenance=p,min_peers=2)
        with self.assertRaises(ValueError): S.compute(*args,provenance=['unknown']*85)

    def test_input_arrays_unchanged(self):
        before = [a.copy() for a in (self.r,self.e,self.i,self.s)]
        self.run_model()
        for old,new in zip(before,(self.r,self.e,self.i,self.s)):
            np.testing.assert_array_equal(old,new)
