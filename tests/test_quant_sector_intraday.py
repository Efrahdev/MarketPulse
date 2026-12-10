from datetime import date, timedelta
from types import SimpleNamespace
from unittest import TestCase
import math
import numpy as np
from market_pulse.intelligence import sector_intraday as I


class Intraday(TestCase):
    def setUp(self):
        rng=np.random.default_rng(45)
        self.o=np.full((32,6),100.)
        self.c=self.o[:,None,:]*np.exp(np.cumsum(rng.normal(0,.003,(32,25,6)),axis=1))
        self.q=np.ones_like(self.c,bool)
        self.e=np.ones_like(self.o,bool)
        self.m=np.broadcast_to(np.array([[1,1,1,0,0,0],[0,0,0,1,1,1]],bool),(32,2,6)).copy()
        self.p=I.Parameters(history=5)

    def run_model(self):
        return I.compute(self.o,self.c,self.q,self.e,self.m,params=self.p)

    def test_scalar_oracle(self):
        out=self.run_model()
        for t in range(1,32):
            for k in range(25):
                r=[self.c[t,k,j]/self.o[t,j]-1 for j in range(6)]
                market=math.fsum(r)/6
                self.assertAlmostEqual(out['market_return'][t,k],market)
                for g in range(2):
                    x=r[g*3:g*3+3]
                    group=math.fsum(x)/3
                    rs=math.log1p(group)-math.log1p(market)
                    self.assertAlmostEqual(out['relative_log'][t,k,g],rs)
                    self.assertAlmostEqual(out['breadth'][t,k,g],sum(v>market for v in x)/3)
                    if k>=3:
                        old=out['relative_log'][t,k-4,g] if k>=4 else 0.
                        acc=rs-2*out['relative_log'][t,k-2,g]+old
                        self.assertAlmostEqual(out['acceleration'][t,k,g],acc)
                    if t>=6:
                        for z,xname in [('impulse','relative_log'),('acceleration_scaled','acceleration')]:
                            vals=out[xname][t-5:t,k,g]
                            if np.isfinite(vals).all():
                                mu=math.fsum(vals)/5
                                sd=math.sqrt(math.fsum((v-mu)**2 for v in vals)/4)
                                self.assertAlmostEqual(out[z][t,k,g],(out[xname][t,k,g]-mu)/sd)

    def test_prefix_sessions_and_slots(self):
        full=self.run_model()
        for t in (1,5,6,7,16,31):
            for k in (1,4,10,24):
                cut=I.compute(self.o[:t],self.c[:t,:k],self.q[:t,:k],self.e[:t],self.m[:t],params=self.p)
                for name,val in cut.items():
                    np.testing.assert_array_equal(val,full[name][:t,:k]) if val.dtype.kind=='U' else np.testing.assert_allclose(val,full[name][:t,:k],equal_nan=True,atol=1e-12)

    def test_current_membership_not_used(self):
        a=self.run_model(); self.e[-1]=False; self.m[-1]=False
        b=self.run_model()
        np.testing.assert_allclose(a['relative_log'],b['relative_log'],equal_nan=True)

    def test_prior_membership_used(self):
        self.e[-2,0]=False
        a=self.run_model()
        self.assertEqual(a['market_expected'][-1,0],5)
        self.assertTrue(np.isnan(a['group_return'][-1,0,0]))

    def test_gap_blocks_remaining_slots_and_calibration(self):
        self.q[20,4,0]=False; a=self.run_model()
        self.assertTrue(np.isfinite(a['market_return'][20,3]))
        self.assertTrue(np.isnan(a['market_return'][20,4:]).all())
        self.assertTrue(np.isfinite(a['raw_market_return'][20,4]))
        self.assertTrue(np.isnan(a['impulse'][21:26,4:]).all())
        self.assertTrue(np.isfinite(a['impulse'][26,4:]).all())

    def test_no_cross_session_or_first_day_signal(self):
        a=self.run_model()
        self.assertTrue(np.isnan(a['market_return'][0]).all())
        self.assertTrue(np.isnan(a['acceleration'][:,:3]).all())
        self.assertTrue(np.isnan(a['impulse'][:6]).all())

    def test_zero_variance(self):
        self.c[:]=100
        a=self.run_model()
        self.assertTrue(np.isnan(a['impulse']).all())
        self.assertTrue((a['anomaly_regime']=='unavailable').all())

    def test_price_units_invariant(self):
        a=self.run_model(); self.o[:,0]*=.2; self.c[:,:,0]*=.2
        b=self.run_model()
        np.testing.assert_allclose(a['relative_log'],b['relative_log'],equal_nan=True,atol=1e-14)

    def test_future_slots_cannot_change_past(self):
        a=self.run_model(); self.c[-1,12:]*=2
        b=self.run_model()
        np.testing.assert_allclose(a['impulse'][-1,:12],b['impulse'][-1,:12],equal_nan=True)
        np.testing.assert_allclose(a['impulse_prior_mean'],b['impulse_prior_mean'],equal_nan=True)

    def test_invalid_shape_and_membership(self):
        with self.assertRaises(ValueError): I.compute(self.o,self.c,self.q,self.e,self.m.astype(int))
        self.m[:,1,0]=True
        with self.assertRaises(ValueError): self.run_model()

    def test_replay_oracle_and_corruption_detection(self):
        from scripts.quant_replay_sector_intraday import scalar_check, prefix_check
        self.q[20,4,0]=False
        self.q[4]=False
        self.e[29,1]=False
        a=self.run_model()
        self.assertGreater(scalar_check(self.o,self.c,self.q,self.e,self.m,a,self.p),0)
        self.assertGreater(prefix_check(self.o,self.c,self.q,self.e,self.m,a,self.p),0)
        a['market_return'][2,0]+=.01
        with self.assertRaisesRegex(AssertionError,'market_return'):
            scalar_check(self.o,self.c,self.q,self.e,self.m,a,self.p)

    def test_nonzero_normalisation_center(self):
        self.c[:, :, :3] *= 1.02
        a=self.run_model()
        self.assertGreater(a['relative_log'][10,0,0],0)
        vals=a['relative_log'][5:10,0,0]
        expected=(a['relative_log'][10,0,0]-vals.mean())/vals.std(ddof=1)
        self.assertAlmostEqual(a['impulse'][10,0,0],expected)

    def test_no_mutation(self):
        originals=[x.copy() for x in (self.o,self.c,self.q,self.e,self.m)]
        self.run_model()
        for a,b in zip(originals,(self.o,self.c,self.q,self.e,self.m)):
            np.testing.assert_array_equal(a,b)


class Buckets(TestCase):
    day=date(2026,12,7)
    def bar(self,k=0,minutes=15,close=101,historical=True):
        return SimpleNamespace(slot=k,minutes=minutes,open=100.,close=close,high=105.,low=99.,historical=historical)

    def adapt(self,bars,cutoff=None):
        return I.from_buckets([self.day],['X'],{('NSE:X',self.day):bars},as_of=cutoff or I.slot_end(self.day,24))

    def test_exact_clock(self):
        o,c,q,h,a=self.adapt([self.bar(),self.bar(1)],I.slot_end(self.day,0))
        self.assertEqual(o[0,0],100.)
        self.assertEqual(c[0,0,0],101.)
        self.assertTrue(q[0,0,0]); self.assertFalse(q[0,1,0]); self.assertEqual(a.sum(),1)
        self.assertFalse(self.adapt([self.bar()],I.slot_end(self.day,0)-timedelta(seconds=1))[2].any())

    def test_partial_invalid_and_source(self):
        o,c,q,h,a=self.adapt([self.bar(0,14),self.bar(1,close=110),self.bar(2,historical=False)])
        self.assertTrue(np.isnan(o).all()); self.assertFalse(q[0,:2].any()); self.assertTrue(q[0,2,0]); self.assertFalse(h[0,2,0])

    def test_duplicate_and_naive_time_rejected(self):
        with self.assertRaises(ValueError): self.adapt([self.bar(),self.bar()])
        with self.assertRaises(ValueError): self.adapt([],I.slot_end(self.day,0).replace(tzinfo=None))

    def test_missing_day_not_compressed(self):
        o,c,q,h,a=I.from_buckets([self.day-timedelta(days=1),self.day],['X'],{('NSE:X',self.day):[self.bar()]},as_of=I.slot_end(self.day,24))
        self.assertTrue(np.isnan(o[0]).all()); self.assertTrue(q[1,0,0]); self.assertEqual(c.shape,(2,25,1))


class RecoveredCalendar(TestCase):
    def test_scheduled_close(self):
        from datetime import time
        d=date(2026,12,4)
        b=SimpleNamespace(slot=24,minutes=15,open=100.,close=101.,high=102.,low=99.,historical=True)
        _,c,q,h,a=I.from_buckets([d],['X'],{('NSE:X',d):[b]},as_of=I.slot_end(d,24),session_closes={d:time(15,15)})
        self.assertEqual(a.sum(),24)
        self.assertFalse(q.any()); self.assertFalse(h.any()); self.assertTrue(np.isnan(c).all())

    def test_offline_recovery_and_overlap(self):
        from datetime import time
        from scripts.quant_replay_sector_intraday import recover_buckets
        d=date(2026,12,4); cutoff=I.slot_end(d,24); closes={d:time(15,15)}
        start=I.slot_end(d,0)-timedelta(minutes=15)
        candles={start+timedelta(minutes=i):(start+timedelta(minutes=i),100.,102.,99.,101.,1,None) for i in range(30)}
        b=SimpleNamespace(slot=0,minutes=15,open=100.,close=101.,high=102.,low=99.,historical=True)
        base={('NSE:X',d):[b]}; raw={'NSE:X':candles}
        result=recover_buckets(base,[d],['X'],raw,closes,cutoff)
        self.assertEqual([v.slot for v in result['NSE:X',d]],[0,1])
        self.assertEqual(len(base['NSE:X',d]),1)
        b.close=100.5
        self.assertEqual(len(recover_buckets(base,[d],['X'],raw,closes,cutoff)['NSE:X',d]),1)
        b.close=101.; del candles[start+timedelta(minutes=20)]
        self.assertEqual(len(recover_buckets(base,[d],['X'],raw,closes,cutoff)['NSE:X',d]),1)
