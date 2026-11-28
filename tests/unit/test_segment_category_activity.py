"""Verify ML1 category activity and exact threshold semantics."""

import unittest

import pandas as pd

from src.segment_category_activity import (
    MODEL_SPEND,
    build_segment_category_activity,
    exceeds_inactive_share_limit,
)


class SegmentCategoryActivityTests(unittest.TestCase):
    def setUp(self):
        self.roster = pd.DataFrame({"user_id": [1, 2, 3, 4, 5], "segment_id": [1, 1, 1, 1, 0]})
        self.eligible = pd.Index([10, 20])
        self.spend = pd.DataFrame(
            {
                "user_id": [1, 2, 3, 4, 5, 1, 2, 3, 4, 5, 1],
                "category_id": [10] * 5 + [20] * 5 + [30],
                MODEL_SPEND: [20.0, 10.0, 10.0, 0.0, 0.0, 60.0, 0.0, 0.0, 0.0, 0.0, 900.0],
                "organic_monthly_spend_validator_rub": [999.0] * 11,
            }
        )

    def test_activity_and_spend_use_model_base_and_full_segment(self):
        table = build_segment_category_activity(self.roster, self.spend, self.eligible)
        self.assertEqual(len(table), 4)
        self.assertEqual(table.dtypes.tolist(), ["int32"] * 4 + ["float64"] * 2)
        flags = exceeds_inactive_share_limit(table)
        self.assertEqual(
            list(
                table.loc[flags, ["segment_id", "category_id"]].itertuples(
                    index=False,
                    name=None,
                )
            ),
            [(0, 10), (0, 20), (1, 20)],
        )
        result = table.set_index(["segment_id", "category_id"])
        self.assertEqual(result.loc[(1, 10), "n_clients"], 4)
        self.assertEqual(result.loc[(1, 10), "n_active_2024"], 3)
        self.assertEqual(result.loc[(1, 10), "share_inactive"], 0.25)
        self.assertAlmostEqual(result.loc[(1, 10), "organic_spend_share"], 0.4)
        self.assertAlmostEqual(result.loc[(1, 20), "organic_spend_share"], 0.6)
        self.assertTrue(result.loc[0, "share_inactive"].eq(1).all())
        self.assertTrue(result.loc[0, "organic_spend_share"].eq(0).all())

    def test_incomplete_grid_and_duplicate_keys_are_rejected(self):
        incomplete = self.spend.drop(index=0)
        for bad in (incomplete, pd.concat([incomplete, self.spend.iloc[[1]]])):
            with self.subTest(rows=len(bad)):
                with self.assertRaisesRegex(ValueError, "exactly once"):
                    build_segment_category_activity(self.roster, bad, self.eligible)


if __name__ == "__main__":
    unittest.main()
