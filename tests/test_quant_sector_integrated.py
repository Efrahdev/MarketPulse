from datetime import date, timedelta, time, datetime
from unittest import TestCase
import numpy as np
from market_pulse.intelligence import sector_integrated as F, sector_regime as S, sector_intraday as I


class Integrated(TestCase):
    def setUp(self):
        self.days = tuple(date(2026,1,1)+timedelta(days=i) for i in range(100))
        self.ids = ('sector:a','sector:b')
        self.closes = {d:time(15,30) for d in self.days}
        self.closes[self.days[-1]] = time(15,15)
        self.ref = ['observed']*len(self.days)
        rng = np.random.default_rng(614)
        r = rng.normal(0,.02,(100,6)); r[0] = np.nan
        self.e = np.ones((100,6),bool)
        self.m = np.broadcast_to(np.array([[1,1,1,0,0,0],[0,0,0,1,1,1]],bool),(100,2,6)).copy()
        self.o = np.full((100,6),100.)
        self.c = self.o[:,None,:]*np.exp(np.cumsum(rng.normal(0,.003,(100,25,6)),axis=1))
        self.q = np.ones_like(self.c,bool)
        self.dp = S.Parameters(history=8); self.ip = I.Parameters(history=5)
        self.d = S.compute(r,self.e,self.m,params=self.dp)
        self.i = I.compute(self.o,self.c,self.q,self.e,self.m,params=self.ip)

    def run_model(self, stop=100, slots=25, short=False, cutoff=None, **extra):
        days = self.days[:stop]; n = stop-int(short)
        kw = dict(daily_days=self.days[:n],intraday_days=days,daily_sectors=self.ids,intraday_sectors=self.ids,
                  reference_provenance=self.ref[:n],session_closes=self.closes,
                  as_of=cutoff or I.slot_end(days[-1],slots-1),daily_params=self.dp,intraday_params=self.ip)
        kw.update(extra)
        return F.assemble({k:v[:n] for k,v in self.d.items()}, {k:v[:stop,:slots] for k,v in self.i.items()}, **kw)

    def test_exact_previous_row_no_same_day(self):
        a = self.run_model()
        for name,v in a['daily'].items():
            np.testing.assert_array_equal(v[1:],self.d[name][:-1])
        self.assertTrue(np.isnan(a['daily']['strength_20'][0]).all())
        self.assertEqual(a['daily_source_index'][0],-1)
        self.d['strength_20'][-1] = 9999
        np.testing.assert_array_equal(a['daily']['strength_20'],self.run_model()['daily']['strength_20'])
        np.testing.assert_array_equal(a['joint']['state'],self.run_model(short=True)['joint']['state'])

    def test_missing_does_not_carry_or_zero(self):
        self.d['strength_20'][-2,0] = np.nan
        self.i['impulse'][-1,4,1] = np.nan
        a = self.run_model()
        self.assertFalse(a['daily_available']['strength_20'][-1,0])
        self.assertEqual(a['joint']['state'][-1,4,0],'unavailable')
        self.assertEqual(a['joint']['state'][-1,4,1],'unavailable')
        self.assertTrue(a['intraday_available']['relative_log'][-1,4,1])

    def scenario(self,strength,relative,impulse,breadth,acc=np.nan,az=np.nan):
        self.d['strength_20'][-2,0] = strength
        self.d['regime'][-2,0] = 'neutral'
        for name,v in [('relative_log',relative),('impulse',impulse),('breadth',breadth),('acceleration',acc),('acceleration_scaled',az)]:
            self.i[name][-1,5,0] = v
        return {k:v[-1,5,0] for k,v in self.run_model()['joint'].items() if v.ndim==3}

    def test_economic_vs_anomaly_direction(self):
        a = self.scenario(2,-.01,2,.8)
        self.assertEqual(a['relative_direction'],'negative')
        self.assertEqual(a['impulse_direction'],'positive')
        self.assertEqual(a['state'],'divergent')

    def test_joint_state_and_emerging(self):
        for args,state,emerging in [((2,.01,1,.6),'confirmation','none'),((-2,-.01,-1,.4),'confirmation','none'),
                                   ((-2,.01,1,.6),'contradiction','upside'),((2,-.01,-1,.4),'contradiction','downside'),
                                   ((.5,.01,1,.6),'emerging_positive','upside'),((-.5,-.01,-1,.4),'emerging_negative','downside'),
                                   ((2,.01,.5,.6),'mixed','none'),((2,.01,1,.4),'divergent','none')]:
            with self.subTest(args=args):
                a = self.scenario(*args)
                self.assertEqual((a['state'],a['emerging']),(state,emerging))

    def test_acceleration_independent(self):
        self.assertEqual(self.scenario(2,.01,1,.8)['acceleration_support'],'unavailable')
        self.assertEqual(self.scenario(2,.01,1,.8,.001,1)['acceleration_support'],'supporting')
        self.assertEqual(self.scenario(2,.01,1,.8,-.001,-1)['acceleration_support'],'opposing')
        self.assertEqual(self.scenario(2,.01,1,.8,-.001,1)['acceleration_support'],'mixed')
        self.assertEqual(self.scenario(2,.01,1,.8,-.001,1)['state'],'confirmation')

    def test_cutoff_and_calendar(self):
        a = self.run_model()
        self.assertFalse(a['clock_available'][-1,24]); self.assertTrue(a['clock_available'][-1,23])
        self.assertTrue(np.isnan(a['intraday']['relative_log'][-1,24]).all())
        b = self.run_model(cutoff=I.slot_end(self.days[-1],5)-timedelta(seconds=1))
        self.assertTrue(b['clock_available'][-1,4]); self.assertFalse(b['clock_available'][-1,5])
        self.assertTrue((b['joint']['state'][-1,5:]=='unavailable').all())
        self.assertTrue(np.isfinite(b['daily']['strength_20'][-1]).all())

    def test_axis_mismatch_and_naive_cutoff(self):
        for kw in [dict(intraday_sectors=self.ids[::-1]),dict(daily_days=self.days[1:]),
                   dict(as_of=datetime(2026,12,1)),dict(session_closes={}),dict(reference_provenance=['observed'])]:
            with self.subTest(kw=kw),self.assertRaises(ValueError): self.run_model(**kw)

    def test_prefix_invariance(self):
        full = self.run_model()
        for t in (1,7,35,99,100):
            for k in (1,4,12,24,25):
                a = self.run_model(stop=t,slots=k)
                for section in ('daily','daily_available','intraday','intraday_available','joint','joint_available'):
                    for name,v in a[section].items():
                        expected=full[section][name][:t] if v.ndim==2 else full[section][name][:t,:k]
                        np.testing.assert_array_equal(v,expected)
                np.testing.assert_array_equal(a['clock_available'],full['clock_available'][:t,:k])
                np.testing.assert_array_equal(a['reference_provenance'],full['reference_provenance'][:t])
