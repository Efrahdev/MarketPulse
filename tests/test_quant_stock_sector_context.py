import unittest
from types import SimpleNamespace
import numpy as np
from market_pulse.intelligence import stock_sector_context as C, stock_leadership as S, stock_ranking as K

class ContextTests(unittest.TestCase):
    def fixture(self):
        labels = np.array([['',''],['A','B'],['B','B']])
        vals = np.array([[np.nan,np.nan],[1.,2.],[9.,8.]])
        comparison = SimpleNamespace(identity=labels, intended=np.ones((3,2),int)*3, observed=np.ones((3,2),int)*3, coverage=np.ones((3,2)), horizon_log={h:vals for h in S.HORIZONS})
        e = np.array([[True,True],[True,False],[True,True]])
        codes = np.array([[0,1],[1,1],[0,0]])
        rel = dict(model_version=S.MODEL_VERSION, eligible=e, **{x:comparison for x in K.LEVELS}, absolute_horizon_log=comparison.horizon_log, peer_level=np.full((3,2),'industry'), fallback_reason=np.full((3,2),'industry'), interval_provenance=['unknown','assumed','verified'])
        states = np.array([['unavailable']*2,['full_hierarchy','peer_leader'],['not_leader']*2])
        ranking = dict(model_version=K.MODEL_VERSION, states={h:states for h in S.HORIZONS}, rankings={'peer':{h:SimpleNamespace(score=vals,percentile=vals*10,population=np.full((3,2),5)) for h in S.HORIZONS}})
        regime=np.array([['unavailable']*2,['leading','lagging'],['leading','lagging']]); joint=np.full((3,2,2),'contradiction')
        integ=dict(daily_source_index=np.arange(3)-1, clock_available=np.array([[True,True],[True,True],[True,False]]), reference_provenance=['unavailable','assumed','verified'], daily={'regime':regime,'strength_20':vals}, intraday={'impulse':np.ones((3,2,2))}, joint={'state':joint,'behaviour':joint})
        kw=dict(sector_ids=('A','B'),sector_codes=codes,eligible=e)
        return rel,ranking,integ,kw

    def test_prior_row_and_membership_change(self):
        r,k,i,kw=self.fixture(); c=C.assemble(r,k,i,**kw); s=C.snapshot(c,r,k,i,2,0)
        self.assertEqual(s['stock_source_index'],1)
        self.assertEqual(s['readings'][20]['score'][0],1.)
        self.assertEqual(s['readings'][20]['state'][0],'full_hierarchy')
        self.assertEqual(s['sector_id'][0],'B'); self.assertEqual(s['alignment'][0],'changed')
        self.assertEqual(s['sector_regime'][0],'lagging'); self.assertEqual(s['sector_id'][1],'')
        self.assertEqual(s['sector_joint_state'][1],'unavailable')
        self.assertEqual(s['stock_provenance'],'assumed')

    def test_first_day_and_clock(self):
        r,k,i,kw=self.fixture(); c=C.assemble(r,k,i,**kw); s=C.snapshot(c,r,k,i,0,0)
        self.assertTrue(np.isnan(s['readings'][5]['score']).all())
        self.assertTrue((s['sector_regime']=='unavailable').all())
        with self.assertRaises(ValueError): C.snapshot(c,r,k,i,2,1)

    def test_wrong_source_rejected(self):
        r,k,i,kw=self.fixture(); i['daily_source_index']=np.arange(3)
        with self.assertRaises(ValueError): C.assemble(r,k,i,**kw)

    def test_future_rows_do_not_change_snapshot(self):
        r,k,i,kw=self.fixture(); c=C.assemble(r,k,i,**kw); a=C.snapshot(c,r,k,i,2,0)
        k['rankings']['peer'][20].score[2]=1000
        kw['sector_codes'][2]=1
        b=C.snapshot(C.assemble(r,k,i,**kw),r,k,i,2,0)
        np.testing.assert_array_equal(a['readings'][20]['score'],b['readings'][20]['score'])
        np.testing.assert_array_equal(a['sector_id'],b['sector_id'])

if __name__=='__main__': unittest.main()
