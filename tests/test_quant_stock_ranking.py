import unittest
import numpy as np
from market_pulse.intelligence import stock_ranking as K, stock_leadership as S


class StockRanking(unittest.TestCase):
    def test_ties_and_small_population(self):
        x = np.array([[1, 2, 2, 4, 5, 10, 20, 30, 40]], float)
        g = np.array([['a']*5 + ['b']*4])
        p, n = K.percentiles(x, g)
        np.testing.assert_allclose(p[0,:5], [0,37.5,37.5,75,100])
        self.assertTrue(np.isnan(p[0,5:]).all())
        np.testing.assert_array_equal(n[0], [5]*5+[4]*4)

    def test_all_tied_and_missing(self):
        x = np.array([[1,1,1,1,1,np.nan]])
        p,n = K.percentiles(x, np.full(x.shape,'a'))
        np.testing.assert_allclose(p[0,:5],50)
        self.assertTrue(np.isnan(p[0,5]))
        self.assertEqual(n[0,5],0)

    def example(self):
        rng = np.random.default_rng(7)
        d = rng.normal(0,.01,(130,8))
        ids = np.full(d.shape,'a')
        return d, ids

    def test_calibration_and_prefix(self):
        d, ids = self.example()
        for h in S.HORIZONS:
            c = S.Comparison(ids,None,None,None,None,d,S._horizons(d,ids))
            scale,q,sd = K.normalise(c,h,K.identity_run(ids))
            for t in range(60+h-1,len(d)):
                x=d[t-h-59:t-h+1]
                mad=np.median(np.abs(x-np.median(x,axis=0)),axis=0)
                expected=1.4826*mad*np.sqrt(h)
                np.testing.assert_allclose(scale[t],expected)
                np.testing.assert_allclose(q[t],d[t-h+1:t+1].sum(axis=0)/expected)
            self.assertTrue(np.isnan(q[:60+h-1]).all())
            cut=d[:125]; ci=ids[:125]
            cc=S.Comparison(ci,None,None,None,None,cut,S._horizons(cut,ci))
            for a,b in zip(K.normalise(cc,h,K.identity_run(ci)),(scale,q,sd)):
                np.testing.assert_allclose(a,b[:125],equal_nan=True)

    def test_horizon_exclusion(self):
        d,ids=self.example(); h=20
        def get(x):
            c=S.Comparison(ids,None,None,None,None,x,S._horizons(x,ids))
            return K.normalise(c,h,K.identity_run(ids))
        a=get(d); d[-h:]*=100; b=get(d)
        np.testing.assert_array_equal(a[0][-1],b[0][-1])
        self.assertFalse(np.allclose(a[1][-1],b[1][-1]))

    def test_missing_identity_and_zero(self):
        d,ids=self.example(); h=5
        d[:,0]=0; d[-20,1]=np.nan; ids[-30:,2]='b'
        c=S.Comparison(ids,None,None,None,None,d,S._horizons(d,ids))
        scale,q,sd=K.normalise(c,h,K.identity_run(ids))
        self.assertTrue(np.isnan(q[-1,:3]).all())
        self.assertTrue(np.isfinite(q[-1,3:]).all())

    def test_states_and_cohorts(self):
        d,ids=self.example(); d[-5:]+=np.arange(8)*.01
        c=S.Comparison(ids,None,None,None,None,d,S._horizons(d,ids))
        p=np.full(ids.shape,'industry',dtype='U11'); p[:,5:]='sector'
        base=dict(model_version=S.MODEL_VERSION,market=c,sector=c,industry=c,peer=c,
                  peer_level=p,absolute_horizon_log=c.horizon_log)
        out=K.compute(base)
        self.assertTrue(np.isnan(out['rankings']['peer'][5].percentile[-1,5:]).all())
        self.assertEqual(out['states'][5][-1,7],'unavailable')
        self.assertEqual(out['states'][5][-1,4],'full_hierarchy')

if __name__=='__main__': unittest.main()
