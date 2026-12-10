"""Independent continuity and corporate-action tests."""
from unittest import TestCase

import numpy as np

from market_pulse.intelligence.return_continuity import reconcile


class ReturnContinuity(TestCase):

    def test_ordinary_price_movement(self):
        r = reconcile([100,95],[90,100])

        np.testing.assert_allclose(
            r.accepted,[np.nan,-0.05],
            atol=1e-15,equal_nan=True
        )

        self.assertEqual(r.reason[1],"continuous")

    def test_first_row_has_no_validated_anchor(self):
        r = reconcile([100],[90])

        self.assertTrue(np.isfinite(r.official[0]))
        self.assertTrue(np.isnan(r.accepted[0]))
        self.assertEqual(r.reason[0],"no_prior_anchor")

    def test_confirmed_split_not_adjusted_twice(self):
        r = reconcile(
            [100,50,55],
            [100,50,50],
            confirmed_factor=[np.nan,0.5,np.nan]
        )

        np.testing.assert_allclose(
            r.accepted,[np.nan,0.0,0.1],
            atol=1e-15,equal_nan=True
        )

        self.assertEqual(
            r.reason[1],"confirmed_adjustment"
        )

    def test_unverified_reference_change(self):
        r = reconcile([100,50],[100,50])

        self.assertEqual(r.official[1],0.0)
        self.assertTrue(np.isnan(r.accepted[1]))

        self.assertEqual(
            r.reason[1],"unverified_reference_change"
        )

    def test_confirmed_factor_disagrees_with_reference(self):
        r = reconcile(
            [100,50],[100,100],
            confirmed_factor=[np.nan,0.5]
        )

        self.assertTrue(np.isnan(r.accepted[1]))

        self.assertEqual(
            r.reason[1],"confirmed_factor_mismatch"
        )

    def test_invalid_factor_rejected(self):
        for bad in (0,-1,np.inf):
            r = reconcile(
                [100,100],[100,100],
                confirmed_factor=[np.nan,bad]
            )

            self.assertTrue(np.isnan(r.accepted[1]))

            self.assertEqual(
                r.reason[1],"invalid_confirmed_factor"
            )

    def test_quality_exclusion_propagates(self):
        r = reconcile(
            [100,50],[100,100],
            quality_ok=[True,False]
        )

        self.assertEqual(r.official[1],-0.5)
        self.assertTrue(np.isnan(r.accepted[1]))
        self.assertEqual(r.reason[1],"quality_rejected")

    def test_missing_prices_do_not_bridge(self):
        r = reconcile(
            [100,np.nan,110,121],
            [90,100,100,110]
        )

        np.testing.assert_allclose(
            r.accepted,[np.nan,np.nan,np.nan,0.1],
            atol=1e-15,equal_nan=True
        )

    def test_multiple_stock_columns(self):
        r = reconcile(
            [[100,200],[110,100]],
            [[90,190],[100,100]],
            confirmed_factor=[
                [np.nan,np.nan],
                [np.nan,0.5]
            ]
        )

        np.testing.assert_allclose(
            r.accepted,
            [[np.nan,np.nan],[0.1,0]],
            atol=1e-15,equal_nan=True
        )

    def test_invalid_shapes_and_empty_axis(self):
        with self.assertRaises(ValueError):
            reconcile([100,110],[100])

        with self.assertRaises(ValueError):
            reconcile(
                [100,110],[100,100],
                quality_ok=[1,1]
            )

        with self.assertRaises(ValueError):
            reconcile(
                [100,110],[100,100],
                confirmed_factor=[1]
            )

        with self.assertRaises(ValueError):
            reconcile(
                [100,110],[100,100],
                rtol=-1
            )

        self.assertEqual(
            reconcile([],[]).accepted.shape,(0,)
        )
