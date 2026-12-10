"""Models 03H–03J: independent expected returns and fail-closed evidence tests."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import json

import numpy as np

from market_pulse import intelligence
from market_pulse.intelligence import corporate_actions as A, return_continuity as C
from market_pulse.intelligence import validated_returns as V, quality
from market_pulse.intelligence import sector_replay as replay

DAYS = tuple(date(2026, 1, 5) + timedelta(days=i) for i in range(4))
EVIDENCE = ("https://example.com/independent-notice",)


def action(symbol="A", day=DAYS[1], numerator=1, denominator=5):
    return A.Event(symbol, day, "share_count", EVIDENCE, numerator, denominator)


def extreme(prior=100., close=64.):
    return A.Event("A", DAYS[1], "verified_extreme", EVIDENCE,
                   prior_close=prior, close=close)


def complex_action():
    return A.Event("A", DAYS[1], "complex", EVIDENCE)


class RegisterTests(TestCase):
    def test_rational_factors_and_order_independent_digest(self):
        a = action(numerator=2, denominator=3)
        b = action(symbol="B", numerator=3, denominator=4)
        self.assertEqual(a.factor, 2/3)
        self.assertEqual(b.factor, 3/4)
        self.assertEqual(A.Registry((a,b)).fingerprint, A.Registry((b,a)).fingerprint)
        self.assertNotEqual(A.Registry((a,)).fingerprint, A.Registry((replace(a,evidence=("https://example.org/new",)),)).fingerprint)

    def test_conflicting_same_day_actions_rejected(self):
        for events in ((action(),action()), (action(),complex_action()), (action(),extreme())):
            with self.assertRaises(ValueError): A.Registry(events)

    def test_invalid_event_fields(self):
        for kwargs in ({"numerator":0}, {"denominator":-2}, {"numerator":1.5},
                       {"numerator":True}, {"numerator":5}, {"evidence":()}, {"evidence":("not-url",)},
                       {"symbol":"bad"}, {"prior_close":100}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError): replace(action(), **kwargs)
        with self.assertRaises(ValueError): replace(extreme(),close=float('nan'))
        with self.assertRaises(ValueError): replace(complex_action(),numerator=1)
        with self.assertRaises(ValueError): A.Registry((),"complete")

    def test_missing_ex_date_is_not_shifted(self):
        reg = A.Registry((action(),))
        with self.assertRaisesRegex(ValueError,"missing exchange session"):
            reg.project((DAYS[0],DAYS[2]),("A",),[[100],[20]],[[100],[100]])

    def test_extreme_bound_to_all_three_prices(self):
        reg = A.Registry((extreme(),))
        c = [[100],[64],[65],[66]]; p = [[99],[100],[64],[65]]
        _, verified, blocked = reg.project(DAYS,("A",),c,p)
        self.assertTrue(verified[1,0]); self.assertEqual(blocked[1,0],"")
        for ci,pi in (([[101],[64],[65],[66]],p), (c,[[99],[101],[64],[65]]),
                      ([[100],[63],[65],[66]],p)):
            _, v, b = reg.project(DAYS,("A",),ci,pi)
            self.assertFalse(v[1,0]); self.assertEqual(b[1,0],"extreme_evidence_mismatch")

    def test_json_roundtrip_and_duplicate_json_key(self):
        path = Path(__file__).resolve().parents[1]/"config/quant_corporate_actions_2026_research.json"
        reg = A.Registry.load(path)
        self.assertEqual(len(reg.events),10)
        self.assertEqual(sum(e.kind=='share_count' for e in reg.events),8)
        self.assertEqual({e.symbol for e in reg.events if e.kind=='complex'}, {'VEDL'})
        self.assertEqual({e.symbol for e in reg.events if e.kind=='verified_extreme'}, {'POLICYBZR'})
        with TemporaryDirectory() as d:
            f=Path(d)/'x.json'; f.write_text('{"version":"a","version":"b"}')
            with self.assertRaisesRegex(ValueError,'Duplicate'): A.Registry.load(f)


class ContinuityTests(TestCase):
    def test_raw_and_adjusted_split_reference_same_economic_return(self):
        for ref in (2132.6, 426.52, 426.5):
            with self.subTest(reference=ref):
                r=C.reconcile([2132.6,421,418.2],[2126.8,ref,421],
                              confirmed_factor=[np.nan,.2,np.nan],allow_unadjusted_reference=True)
                self.assertAlmostEqual(r.accepted[1],421*5/2132.6-1,places=14)
                self.assertAlmostEqual(r.official[1],421/ref-1,places=14)
                self.assertAlmostEqual(r.accepted[2],418.2/421-1,places=14)
                self.assertTrue(r.reason[1].startswith('confirmed_adjustment_'))

    def test_inconsistent_reference_and_unknown_factor_fail(self):
        for factor in (0,-1,np.inf,np.nan,.2):
            r=C.reconcile([100,20],[100,77],confirmed_factor=[np.nan,factor],allow_unadjusted_reference=True)
            self.assertTrue(np.isnan(r.accepted[1]))

    def test_small_bonus_that_would_pass_extreme_filter(self):
        r=C.reconcile([100,76],[100,100],confirmed_factor=[np.nan,.75],allow_unadjusted_reference=True)
        self.assertAlmostEqual(r.accepted[1],76/75-1)
        self.assertAlmostEqual(r.official[1],-.24)

    def test_consolidation(self):
        r=C.reconcile([10,21],[10,10],confirmed_factor=[np.nan,2.],allow_unadjusted_reference=True)
        self.assertAlmostEqual(r.accepted[1],.05)

    def test_raw_reference_must_not_match_without_evidence_if_already_adjusted(self):
        r=C.reconcile([100,50],[100,50],allow_unadjusted_reference=True)
        self.assertTrue(np.isnan(r.accepted[1]))
        self.assertEqual(r.reason[1],"unverified_reference_change")

    def test_price_anchor_is_structural_not_return_threshold(self):
        c=np.array([100.,20.,21.,22.,23.,24.,25.,26.])
        o=c.copy(); h=c.copy(); l=c.copy(); v=np.ones_like(c)
        o[2]=np.nan; h[3]=21; l[4]=24; v[5]=-1; v[6]=np.inf; v[7]=np.nan
        np.testing.assert_array_equal(quality.price_anchor_mask(o,h,l,c,v),
                                      [True,True,False,False,False,False,False,True])


class FakeConnection:
    """SQL adapter contract fixture; real DuckDB integration is run on laptop."""
    def __init__(self, close, previous, invalid_row=None):
        self.close, self.previous = close, previous
        self.invalid_row = invalid_row
    def execute(self, sql, args):
        if 'FROM ref.trading_day' in sql:
            rows=[(d,'regular',True) for d in DAYS]
        elif 'FROM clean.stock_eod_1d' in sql:
            rows=[(d,'A',c,c,c,c,p,-1 if i==self.invalid_row else 1000)
                  for i,(d,c,p) in enumerate(zip(DAYS,self.close,self.previous))]
        else:
            raise AssertionError('Unexpected SQL: '+sql)
        return SimpleNamespace(fetchall=lambda:rows)


class AdapterTests(TestCase):
    def load(self, close, previous, register=None, invalid_row=None):
        panel=SimpleNamespace(provisional=False,sessions=DAYS,symbols=('A',),
                              as_of_time=datetime(2026,1,9,tzinfo=timezone.utc),
                              close=np.array(close,float)[:,None],prev_close=np.array(previous,float)[:,None],index_close={})
        # Mock only calendar availability; the SQL loader, continuity and
        # all numeric transformations execute unchanged.
        availability=SimpleNamespace(usable_eod_sessions=lambda sessions, cutoff:sessions)
        with patch.object(intelligence,'availability',availability,create=True):
            return V.load_research(FakeConnection(close,previous,invalid_row),panel,
                                   allow_unverified_history=True,corporate_actions=register)

    def test_raw_split_end_to_end_and_default_is_unchanged(self):
        c=[100,20,21,22]; p=[99,100,20,21]
        old=self.load(c,p)
        new=self.load(c,p,A.Registry((action(),)))
        self.assertEqual(old.model_version,V.MODEL_VERSION)
        self.assertIsNone(old.anchor_session)
        self.assertTrue(np.isnan(old.analytical[1,0])); self.assertTrue(np.isnan(old.analytical[2,0]))
        self.assertEqual(new.model_version,V.ACTION_MODEL_VERSION)
        np.testing.assert_allclose(new.analytical[:,0],[np.nan,0,.05,22/21-1],equal_nan=True,atol=1e-14)
        np.testing.assert_array_equal(new.official_exchange,old.official_exchange)
        self.assertTrue(new.anchor_session.all())
        self.assertIn('partial_corporate_action_coverage',new.source_context)
        self.assertNotEqual(old.fingerprint,new.fingerprint)
        with self.assertRaises(ValueError): new.anchor_session[1,0]=False

    def test_valid_extreme_is_retained_and_marked(self):
        c=[100,64,65,66]; p=[99,100,64,65]
        new=self.load(c,p,A.Registry((extreme(),)))
        self.assertAlmostEqual(new.analytical[1,0],-.36)
        self.assertEqual(new.exchange_reason[1,0],'corroborated_market_extreme')
        self.assertTrue(new.anchor_session[1,0])

    def test_unverified_extreme_quarantines_interval_but_not_structural_anchor(self):
        new=self.load([100,64,65,66],[99,100,64,65],A.Registry(()))
        self.assertTrue(np.isnan(new.analytical[1,0])); self.assertEqual(new.exchange_reason[1,0],'quality_rejected')
        self.assertAlmostEqual(new.analytical[2,0],65/64-1)
        self.assertTrue(new.anchor_session[1,0])

    def test_conflicting_external_evidence_blocks_anchor(self):
        new=self.load([100,63,65,66],[99,100,63,65],A.Registry((extreme(),)))
        self.assertEqual(new.exchange_reason[1,0],'extreme_evidence_mismatch')
        self.assertFalse(new.anchor_session[1,0]); self.assertEqual(new.exchange_reason[2,0],'prior_anchor_rejected')
        self.assertAlmostEqual(new.analytical[3,0],66/65-1)

    def test_complex_event_blocks_even_small_move_then_resumes(self):
        new=self.load([100,99,98,99],[99,100,99,98],A.Registry((complex_action(),)))
        self.assertTrue(np.isnan(new.analytical[1,0])); self.assertEqual(new.exchange_reason[1,0],'unresolved_corporate_action')
        self.assertTrue(new.anchor_session[1,0]); self.assertAlmostEqual(new.analytical[2,0],98/99-1)

    def test_factor_does_not_bypass_structural_invalidity_or_corrected_extreme(self):
        reg=A.Registry((action(),))
        new=self.load([100,20,21,22],[99,100,20,21],reg,invalid_row=1)
        self.assertFalse(new.anchor_session[1,0]); self.assertTrue(np.isnan(new.analytical[1:3,0]).all())
        new=self.load([100,10,11,12],[99,100,10,11],reg)
        self.assertTrue(np.isnan(new.analytical[1,0])); self.assertTrue(new.anchor_session[1,0])

    def test_muhurat_folding_uses_corrected_intervals(self):
        c=np.array([100,20,22,23.1])[:,None]; p=np.array([99,100,20,22])[:,None]
        f=np.array([np.nan,.2,np.nan,np.nan])[:,None]; ok=np.ones(c.shape,bool)
        kwargs=dict(quality_ok=ok,anchor_ok=ok,confirmed_factor=f,action_aware=True)
        new=V.prepare(DAYS,(DAYS[0],DAYS[2],DAYS[3]),('A',),c,p,**kwargs)
        self.assertAlmostEqual(new.analytical[1,0],.1); self.assertAlmostEqual(new.accepted_session[1,0],.1)
        self.assertAlmostEqual(new.official_session[1,0],.1)
        cut=V.prepare(DAYS[:3],(DAYS[0],DAYS[2]),('A',),c[:3],p[:3],quality_ok=ok[:3],anchor_ok=ok[:3],confirmed_factor=f[:3],action_aware=True)
        np.testing.assert_array_equal(cut.analytical,new.analytical[:2])

    def test_blocked_reason_and_verified_mask_cannot_be_used_in_legacy(self):
        c=np.array([100,99,98,99.])[:,None]; p=np.array([99,100,99,98.])[:,None]; ok=np.ones(c.shape,bool)
        b=np.full(c.shape,'',dtype='U40'); b[1,0]='unresolved_corporate_action'
        with self.assertRaises(ValueError): V.prepare(DAYS,DAYS,('A',),c,p,quality_ok=ok,anchor_ok=ok,blocked_reason=b)
        with self.assertRaises(ValueError): V.prepare(DAYS,DAYS,('A',),c,p,quality_ok=ok,anchor_ok=ok,verified_extreme=ok)

    def test_sector_eligibility_uses_anchor_and_not_raw_split_return(self):
        from test_quant_sector_replay import Replay
        fixture=Replay(); fixture.setUp()
        fixture.v.official_session[90,0] = -.8
        old,_,_=replay.align(fixture.inputs,fixture.v)
        self.assertFalse(old[90,0])
        fixture.v.anchor_session=np.ones_like(old,dtype=bool)
        e,_,g=replay.align(fixture.inputs,fixture.v)
        self.assertTrue(e[90,0])
        from market_pulse.intelligence import sector_regime as S
        out=S.compute(fixture.v.analytical,e,g.matrix)
        # The incomplete return remains unavailable on day 90, but the
        # stock is intended (and observed) in the very next interval.
        self.assertTrue(np.isnan(out['market_return'][90]))
        self.assertEqual(out['market_expected'][91],6)
        self.assertEqual(out['market_observed'][91],6)
        fixture.v.anchor_session[90,0]=False
        e2,_,_=replay.align(fixture.inputs,fixture.v)
        self.assertFalse(e2[90,0])
