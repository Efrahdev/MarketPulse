"""Historical reference prefix integrity."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase

import numpy as np

from market_pulse.intelligence import quality, snapshots
from market_pulse.intelligence.panel import ARRAYS
from market_pulse.intelligence import membership_history as H
from market_pulse.intelligence import reference_timeline as R


class PrefixIntegrity(TestCase):

    def quality_panel(self):
        return SimpleNamespace(
            T=1,N=2,provisional=False,
            sessions=[date(2026,12,7)],
            symbols=["AAA","BBB"],
            close=np.array([[100.0,100.0]]),
            open=np.array([[99.0,99.0]]),
            high=np.array([[101.0,101.0]]),
            low=np.array([[98.0,98.0]]),
            volume=np.array([[100.0,-1.0]]),
            fut_oi=np.array([[50.0,np.nan]]),
            ret=np.array([[0.01,0.01]]),
            delivery_qty=np.array([[60.0,np.nan]]),
            fno=np.array([[True,True]])
        )

    def test_coverage_uses_only_tracked_stocks(self):
        p = self.quality_panel()

        raw,_,_ = quality.panel_checks(p)

        valid,coverage,issues = quality.panel_checks(
            p,tracked=np.array([[True,False]])
        )

        np.testing.assert_array_equal(raw,valid)

        self.assertEqual(coverage[0]["prices"],1.0)
        self.assertEqual(coverage[0]["valid"],1.0)
        self.assertEqual(coverage[0]["delivery"],1.0)
        self.assertEqual(coverage[0]["futures_oi"],1.0)
        self.assertEqual(issues,[])

    def test_empty_historical_universe_has_unknown_coverage(self):
        _,coverage,issues = quality.panel_checks(
            self.quality_panel(),
            tracked=np.array([[False,False]])
        )

        for field in ("prices","valid","delivery","futures_oi"):
            self.assertIsNone(coverage[0][field])

        self.assertEqual(issues,[])

    def make_result(self,timeline):
        T = len(timeline.decisions)
        N = len(timeline.symbols)

        data = {
            name:np.ones((T,N),dtype=float)
            for name in set(ARRAYS) | {"ret"}
        }

        p = SimpleNamespace(
            T=T,N=N,
            symbols=list(timeline.symbols),
            sessions=[d.date() for d in timeline.decisions],
            fno=np.zeros((T,N),dtype=bool),
            in_ban=np.zeros((T,N),dtype=bool),
            expiry=np.zeros(T,dtype=bool),
            index_close={"NIFTY":np.ones(T)},
            provisional=False,
            **data
        )

        return SimpleNamespace(
            model_version="test-model",
            inputs=SimpleNamespace(
                panel=p,
                adjustments=[],
                reference_timeline=timeline
            )
        )

    def timelines(self):
        t0 = datetime(2026,12,7,tzinfo=timezone.utc)
        t1 = t0 + timedelta(days=1)

        first = H.capture(t0,["AAA"],{})
        second = H.capture(t1,["AAA","BBB"],{})

        return (
            R.build([t0,t1],[first]),
            R.build([t0,t1],[first,second])
        )

    def test_future_symbol_cannot_change_historical_fingerprint(self):
        a,b = map(self.make_result,self.timelines())

        self.assertEqual(
            snapshots.fingerprint(a,0),
            snapshots.fingerprint(b,0)
        )

        self.assertNotEqual(
            snapshots.fingerprint(a,1),
            snapshots.fingerprint(b,1)
        )

    def test_relevant_inputs_and_future_adjustments(self):
        timeline,_ = self.timelines()
        result = self.make_result(timeline)

        old = snapshots.fingerprint(result,0)

        result.inputs.adjustments.append(
            ("AAA",date(2026,12,8))
        )

        self.assertEqual(old,snapshots.fingerprint(result,0))

        result.inputs.panel.in_ban[0,0] = True

        self.assertNotEqual(old,snapshots.fingerprint(result,0))
