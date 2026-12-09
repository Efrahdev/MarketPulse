from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import numpy as np
from market_pulse.intelligence import sector_replay as A, sector_regime as S
from market_pulse.intelligence import membership_history as H, reference_timeline as T
from market_pulse.intelligence.reference import Classification

@dataclass
class Panel:
    sessions: tuple
    symbols: tuple
    close: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    ret: np.ndarray
    volume: np.ndarray
    turnover: np.ndarray
    fut_oi: np.ndarray
    delivery_qty: np.ndarray
    fno: np.ndarray
    provisional: bool=False
    @property
    def T(self): return len(self.sessions)
    @property
    def N(self): return len(self.symbols)

class Replay(TestCase):
    def setUp(self):
        self.days=tuple(date(2025,1,1)+timedelta(days=i) for i in range(130))
        symbols=tuple('ABCDEF')
        r=np.random.default_rng(17).normal(0,.01,(130,6)); r[0]=np.nan; r[90,0]=np.nan
        close=np.full(r.shape,100.)
        official=np.nan_to_num(r,nan=0.)
        p=Panel(self.days,symbols,close,close,close,close,np.full(r.shape,999.),close,np.full(r.shape,1e9),close,close,np.zeros(r.shape,bool))
        cuts=tuple(datetime.combine(d,time(15,30),timezone(timedelta(hours=5,minutes=30))) for d in self.days)
        cls={s:Classification(s,s,'x','Macro','S1' if j<3 else 'S2','Industry1' if j<3 else 'Industry2','Basic') for j,s in enumerate(symbols)}
        obs=H.capture(cuts[10],symbols,cls)
        tl=T.build(cuts,[obs],assumed=obs)
        self.inputs=SimpleNamespace(panel=p,reference_timeline=tl,clock='daily')
        self.v=SimpleNamespace(sessions=self.days,symbols=symbols,analytical=r,official_session=official,source_context='synthetic',fingerprint='test',model_version='test')

    def test_adapter_does_not_use_legacy_returns(self):
        e,_,g=A.align(self.inputs,self.v)
        self.assertTrue(e[-1].all()); self.assertEqual(g.matrix.shape,(130,2,6))
        self.assertFalse(e[0].any())

    def test_axis_rejection(self):
        self.v.symbols=self.v.symbols[::-1]
        with self.assertRaisesRegex(ValueError,'axes differ'): A.align(self.inputs,self.v)

    def test_provisional_rejected(self):
        self.inputs.panel=replace(self.inputs.panel,provisional=True)
        with self.assertRaises(ValueError): A.align(self.inputs,self.v)

    def test_report_provenance_and_gap(self):
        report=A.report(self.inputs,self.v)
        s=report['summary']; self.assertEqual(s['reference_rows'],{'assumed':10,'verified':120})
        self.assertIsNone(report['output']['market_return'][90]); self.assertIsNotNone(report['output']['raw_market_return'][90])
        self.assertGreater(s['scalar_cells'],0); self.assertGreater(s['prefix_cells'],0)
        self.assertEqual(s['market_coverage_failures'],1)
        self.assertEqual(s['market_raw_but_gated'],1)
        self.assertGreater(s['availability']['strength_20'],0)

    def test_scalar_oracle_detects_corruption(self):
        e,_,g=A.align(self.inputs,self.v); p=S.Parameters(); r=self.v.analytical
        out=S.compute(r,e,g.matrix,params=p); out['market_return'][20]+=0.01
        with self.assertRaises(AssertionError): A.scalar_check(r,e,g.matrix,out,p)

    def test_no_assumed_membership_does_not_become_eligible(self):
        tl=self.inputs.reference_timeline
        self.inputs.reference_timeline=T.build(tl.decisions,[tl.observations[-1]])
        e,reason,_=A.align(self.inputs,self.v)
        self.assertFalse(e[:10].any()); self.assertTrue((reason[:10]==6).all())
