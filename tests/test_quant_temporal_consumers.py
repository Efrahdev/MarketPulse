"""Model 02G: row-specific analytical consumers."""
from types import SimpleNamespace
from unittest import TestCase

import numpy as np

from market_pulse.intelligence import selection, modules


def evidence(matrix, names):
    matrix = np.asarray(matrix, dtype=bool)

    return SimpleNamespace(
        matrix=matrix,
        matrix_at=lambda t: matrix[t],
        ids=list(names),
        names=list(names),
        values={"eligible_members": matrix.sum(axis=2)}
    )


class TemporalConsumers(TestCase):

    def setUp(self):
        self.ind = evidence(
            [
                [[1,1,0],[0,0,1]],
                [[0,1,0],[1,0,0]]
            ],
            ["industry:x","industry:y"]
        )

        self.sec = evidence(
            [
                [[1,1,1]],
                [[1,1,1]]
            ],
            ["sector:a"]
        )

        self.result = SimpleNamespace(
            evidence={"industry": self.ind, "sector": self.sec},
            inputs=SimpleNamespace(
                classification={},
                panel=SimpleNamespace(N=3),
                reference_timeline=SimpleNamespace(
                    included=np.ones((2,3), dtype=bool)
                )
            )
        )

        self.settings = {
            "taxonomy": {"min_industry_members": 1}
        }

    def groups(self, t):
        return selection.primary_groups(
            self.result, t, settings=self.settings
        )

    def test_primary_group_follows_historical_row(self):
        self.assertEqual(self.groups(0)[0][:3], ("industry",0,0))
        self.assertEqual(self.groups(1)[0][:3], ("industry",1,0))

    def test_missing_industry_uses_known_sector(self):
        group = self.groups(1)[2]
        self.assertEqual(group[:3], ("sector",0,None))
        self.assertIn("unavailable", group[3])

    def test_missing_sector_or_membership_blocks_primary_group(self):
        self.sec.matrix[1,0,0] = False
        self.result.inputs.reference_timeline.included[1,1] = False

        groups = self.groups(1)

        self.assertIsNone(groups[0][0])
        self.assertIsNone(groups[1][0])

    def test_propagation_uses_common_eligible_cohort(self):
        matrix = np.ones((6,1,3), dtype=bool)
        matrix[0,0,2] = False

        ev = evidence(matrix, ["sector:a"])

        rs = np.ones((6,3))
        rs[0] = [1,-1,-1]
        rs[5] = [-1,1,1]

        eligible = np.ones((6,3), dtype=bool)
        eligible[0,1] = False

        result = modules.propagation(
            ev,
            SimpleNamespace(values={"rs_market_20": rs}),
            eligible, 5
        )[0]

        self.assertEqual(result["cohort"], 1)
        self.assertEqual(result["new_entrants_5"], 0)
        self.assertEqual(result["leavers_5"], 1)
