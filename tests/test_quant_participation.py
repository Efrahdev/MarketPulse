import unittest
from datetime import datetime, timezone, timedelta
import numpy as np
try:
    from market_pulse.intelligence.participation import calibrate, minute_history, available_at, Status
except ModuleNotFoundError:
    from participation import calibrate, minute_history, available_at, Status

class TestParticipation(unittest.TestCase):
    def setUp(self):
        self.x = np.array([1.,2.,2.,4.,0.,5.])[:,None]
        self.e = np.ones_like(self.x, bool)
    def test_ties_and_prior(self):
        a=calibrate(self.x,self.e,windows=(2,))[2]
        self.assertEqual(a['percentile'][2,0],75)
        self.assertEqual(a['ratio'][2,0],2/1.5)
        self.assertEqual(a['percentile'][4,0],0)
    def test_missing_no_extension(self):
        h=self.x.copy(); h[2]=np.nan
        a=calibrate(self.x,self.e,history=h,windows=(2,))[2]
        self.assertTrue(np.isnan(a['percentile'][3,0]))
        self.assertEqual(a['support'][3,0],1)
        self.assertEqual(a['status'][3,0],Status.HISTORY_MISSING)
        self.assertTrue(np.isfinite(a['percentile'][5,0]))
    def test_signed_and_zero(self):
        x=np.array([0.,0.,1.,-1.])[:,None]; e=np.ones_like(x,bool)
        a=calibrate(x,e,windows=(2,))[2]
        self.assertEqual(a['percentile'][2,0],100)
        self.assertTrue(np.isnan(a['ratio'][2,0]))
        b=calibrate(x,e,windows=(2,),ratio=False)[2]
        self.assertEqual(b['percentile'][3,0],0)
        self.assertTrue(np.isnan(b['ratio']).all())
    def test_structural_vs_missing(self):
        op=np.array([0,1,0,1,1,1],bool)
        a=calibrate(self.x,self.e,opportunity=op,interval=True,ratio=False,windows=(2,))[2]
        self.assertEqual(a['percentile'][4,0],0)
        self.assertEqual(a['status'][2,0],Status.STRUCTURAL)
        x=self.x.copy(); x[3]=np.nan
        b=calibrate(x,self.e,opportunity=op,interval=True,ratio=False,windows=(2,))[2]
        self.assertTrue(np.isnan(b['percentile'][4,0]))
    def test_units_and_eligibility(self):
        ep=np.zeros_like(self.x,int); ep[3:]=1
        a=calibrate(self.x,self.e,epoch=ep,windows=(2,))[2]
        self.assertEqual(a['status'][4,0],Status.UNIT_RESET)
        self.assertEqual(a['status'][5,0],Status.AVAILABLE)
        e=self.e.copy(); e[3]=False
        b=calibrate(self.x,e,windows=(2,))[2]
        self.assertEqual(b['status'][5,0],Status.INELIGIBLE)
    def test_expost_does_not_gate_current(self):
        full=np.full_like(self.x,10.); full[2]=1
        hist,bad,known=minute_history({'a':self.x,'b':self.x/2},full)
        self.assertTrue(bad[2,0]); self.assertTrue(np.isnan(hist['b'][2,0]))
        a=calibrate(self.x,self.e,history=hist['a'],windows=(2,))[2]
        self.assertEqual(a['percentile'][2,0],75)
        self.assertTrue(np.isnan(a['percentile'][3,0]))
        full[0]=np.nan
        h,_,k=minute_history({'a':self.x},full)
        self.assertFalse(k[0,0]); self.assertTrue(np.isnan(h['a'][0,0]))
    def test_availability(self):
        t=datetime(2026,1,1,tzinfo=timezone.utc); later=t+timedelta(hours=1)
        self.assertEqual(available_at(t,mode='historical_assumed'),t)
        self.assertIsNone(available_at(t,mode='operational',received_at=t))
        self.assertEqual(available_at(t,mode='operational',received_at=t,validated_at=later),later)
        with self.assertRaises(ValueError):
            available_at(t,mode='operational',received_at=later,validated_at=t)
    def test_prefix(self):
        a=calibrate(self.x,self.e,windows=(2,))[2]
        b=calibrate(self.x[:4],self.e[:4],windows=(2,))[2]
        for key in a: np.testing.assert_array_equal(a[key][:4],b[key])

if __name__=='__main__': unittest.main()
