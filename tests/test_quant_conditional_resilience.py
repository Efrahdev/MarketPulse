import unittest
import numpy as np
from market_pulse.intelligence import conditional_resilience as C


class TestResilience(unittest.TestCase):
    def setup_data(self):
        rng=np.random.default_rng(42)
        r=rng.normal(0,.01,(220,2)); m=rng.normal(0,.01,r.shape); p=rng.normal(0,.01,r.shape)
        e=m+p; ids=np.full(r.shape,'peer:a'); elig=np.ones(r.shape,bool)
        return [r,m,p,e,ids,elig]

    def test_scalar(self):
        r,m,p,e,ids,elig=self.setup_data(); d=C.daily(r,m,p,e,ids,elig)
        t=180; i=0; past=r[t-60:t,i]; q=1.4826*np.median(np.abs(past-np.median(past)))
        self.assertAlmostEqual(d['z'][t,i],r[t,i]/q)
        self.assertAlmostEqual(d['peer_threshold'][t,i],np.quantile(p[t-90:t,i],.2))
        self.assertEqual(d['event'][t,i],int((p[t,i]<0 and p[t,i]<=d['peer_threshold'][t,i]) or (m[t,i]<0 and m[t,i]<=d['market_threshold'][t,i])))

    def test_prefix_and_current(self):
        x=self.setup_data(); a=C.daily(*x); b=C.daily(*(v[:180] for v in x))
        for k in a: np.testing.assert_array_equal(a[k][:180],b[k])
        for w in C.WINDOWS:
            pa=C.persistence(x[0],a,w); pb=C.persistence(x[0][:180],b,w)
            for k in pa: np.testing.assert_array_equal(pa[k][:180],pb[k])
        x[0][180:]+=.01; c=C.daily(*x)
        for k in a: np.testing.assert_array_equal(a[k][:180],c[k][:180])
        np.testing.assert_array_equal(a['scale'][180],c['scale'][180])
        np.testing.assert_array_equal(a['stress_median'][180],c['stress_median'][180])

    def test_missing_and_identity(self):
        x=self.setup_data(); x[0][170,0]=np.nan; x[0][171,0]=np.nan; x[4][175:,1]='peer:b'
        d=C.daily(*x); self.assertTrue(np.isnan(d['z'][180]).all()); self.assertEqual(d['event'][180,1],-1)
        x[0][171,0]=.01; d=C.daily(*x); self.assertTrue(np.isfinite(d['z'][180,0]))

    def test_constant_and_eligibility(self):
        x=self.setup_data(); x[0][:,0]=0.; x[5][-1,1]=False; d=C.daily(*x)
        self.assertTrue(np.isnan(d['z'][:,0]).all()); self.assertFalse(d['selectable'][-1].any())

    def test_stress_median_ties(self):
        x=self.setup_data(); x[1][:]=-.02; x[2][:]=-.01; x[0][:]=.01; x[0][::2]=.02
        d=C.daily(*x); self.assertEqual(d['event'][-1,0],1); self.assertEqual(d['stress_n'][-1,0],60)
        self.assertAlmostEqual(d['stress_median'][-1,0],.015); self.assertAlmostEqual(d['conditional_percentile'][-1,0],25.)
        self.assertLess(d['adjusted_z'][-1,0],0)

    def test_persistence_episodes_and_gaps(self):
        r=np.ones((21,1))*.01; ev=np.zeros((21,1),np.int8); ev[[1,2,5,8,20]]=1
        d=dict(identity=np.full(r.shape,'a'),event=ev,z=r.copy(),adjusted_z=r.copy(),expected_loss=ev.copy())
        a=C.persistence(r,d,20); self.assertEqual(a['opportunities'][-1,0],5); self.assertEqual(a['known_starts'][-1,0],4); self.assertEqual(a['complete_episodes'][-1,0],3); self.assertEqual(a['positive_episodes'][-1,0],3)
        self.assertEqual(a['frequency'][-1,0],1.)
        ev[4]=-1; r[2]=np.nan; b=C.persistence(r,d,20)
        self.assertEqual(b['unknown'][-1,0],1); self.assertEqual(b['observed'][-1,0],4); self.assertTrue(np.isnan(b['frequency'][-1,0])); self.assertEqual(b['complete_episodes'][-1,0],1)

    def test_no_double_count(self):
        x=self.setup_data(); x[1][:]=-.01; x[2][:]=-.02; d=C.daily(*x)
        self.assertEqual(d['market_event'][-1,0],1); self.assertEqual(d['peer_event'][-1,0],1); self.assertEqual(d['event'][-1,0],1)
        a=C.persistence(x[0],d,40); self.assertEqual(a['opportunities'][-1,0],40); self.assertEqual(a['complete_episodes'][-1,0],0)

    def test_unknown_factor_and_threshold(self):
        x=self.setup_data(); x[0][-1,0]=np.nan; x[1][-1,0]=np.nan; x[2][-1,0]=-.05
        a=C.daily(*x); self.assertEqual(a['peer_event'][-1,0],1); self.assertEqual(a['market_event'][-1,0],-1); self.assertEqual(a['event'][-1,0],-1)
        self.assertTrue(np.isfinite(a['peer_threshold'][-1,0])); self.assertTrue(np.isfinite(a['scale'][-1,0]))
        x[2][-1,0]=.05; b=C.daily(*x)
        np.testing.assert_array_equal(a['peer_threshold'][-1],b['peer_threshold'][-1]); self.assertEqual(b['peer_event'][-1,0],0)
