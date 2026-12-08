"""Temporal membership persistence and institutional availability."""
from datetime import date
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import duckdb
import numpy as np

from market_pulse.intelligence import (
    availability,universe,institutional
)
from market_pulse.intelligence import membership_history as H
from market_pulse.intelligence import reference_timeline as R


class TemporalPersistence(TestCase):

    def setUp(self):
        self.db = duckdb.connect(":memory:")
        self.addCleanup(self.db.close)

        self.days = [
            date(2026,12,4),
            date(2026,12,7),
            date(2026,12,8)
        ]

        self.cuts = [
            availability.at(d,availability.time(15,30))
            for d in self.days
        ]

        first = H.capture(self.cuts[1],["AAA","BBB"],{})
        second = H.capture(self.cuts[2],["BBB"],{})

        self.timeline = R.build(
            self.cuts,[first,second]
        )

        self.panel = SimpleNamespace(
            T=3,N=2,provisional=False,
            sessions=self.days,
            symbols=["AAA","BBB"],
            close=np.full((3,2),100.0),
            fno=np.ones((3,2),dtype=bool)
        )

        self.eligible = self.timeline.included.copy()

        self.reason = np.array([
            [6,6],[0,0],[5,0]
        ])

    def persist(self,**kwargs):
        return universe.store_temporal(
            self.db,self.panel,self.eligible,
            self.reason,self.timeline,**kwargs
        )

    def test_membership_states_and_provenance(self):
        self.assertEqual(self.persist(),6)

        rows = self.db.execute("""
            SELECT configured,provenance,eligible,reason
            FROM intel.temporal_universe_membership
            WHERE symbol='AAA' ORDER BY trade_date
        """).fetchall()

        self.assertEqual(rows,[
            (None,"unknown",False,"membership_unknown"),
            (True,"verified",True,"eligible"),
            (False,"verified",False,"outside_universe")
        ])

    def test_repeated_persistence_does_not_duplicate_rows(self):
        self.persist()
        self.persist(sessions={self.days[-1]})

        count = self.db.execute("""
            SELECT count(*)
            FROM intel.temporal_universe_membership
        """).fetchone()[0]

        self.assertEqual(count,6)

    def test_impossible_eligibility_is_rejected(self):
        self.eligible[0,0] = True

        with self.assertRaisesRegex(ValueError,"Non-member"):
            self.persist()


class InstitutionalAvailability(TestCase):

    def setUp(self):
        self.days = [
            date(2026,12,4),date(2026,12,7)
        ]

        self.result = SimpleNamespace(
            inputs=SimpleNamespace(
                panel=SimpleNamespace(
                    T=2,sessions=self.days,
                    provisional=False
                ),
                classification={
                    "AAA":SimpleNamespace(sector="Sector A")
                },
                reference_timeline=None
            )
        )

    def test_overlay_receives_requested_session_cutoff(self):
        conn = object()

        with patch.object(
            institutional,"overlay"
        ) as overlay:
            institutional.daily_overlay(conn,self.result,0,{})

        overlay.assert_called_once_with(
            conn,
            availability.daily_decision_time(self.days[0]),
            ["Sector A"],{}
        )

    def test_future_flow_is_not_visible_to_earlier_session(self):
        early = availability.daily_decision_time(self.days[0])
        late = availability.daily_decision_time(self.days[1])

        self.assertLess(early,late)

        with duckdb.connect(":memory:") as conn:
            conn.execute("CREATE SCHEMA intel")

            conn.execute("""
                CREATE TABLE intel.fpi_flow (
                    period_end DATE,
                    fpi_sector VARCHAR,
                    net_investment_cr DOUBLE,
                    auc_cr DOUBLE,
                    published_on DATE,
                    available_at TIMESTAMPTZ
                )
            """)

            conn.execute("""
                INSERT INTO intel.fpi_flow
                VALUES (?,?,?,?,?,?)
            """,[
                date(2026,11,30),
                "Synthetic Sector",
                100.0,1000.0,
                late.date(),late
            ])

            old = institutional.daily_overlay(
                conn,self.result,0
            )

            self.assertEqual(old["status"],"unavailable")

            with patch.object(
                institutional,"crosswalk",
                return_value={
                    "synthetic sector":("Sector A","exact")
                }
            ):
                current = institutional.daily_overlay(
                    conn,self.result,1
                )

            self.assertEqual(current["status"],"available")

            self.assertEqual(
                current["sectors"]["Sector A"]["net_investment_cr"],
                100.0
            )
