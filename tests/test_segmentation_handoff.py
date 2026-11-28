"""Integration handoff tests using small historical and ML2-shaped fixtures."""

import unittest

import pandas as pd

from src.category_segmentation import CATEGORY_GROUPS
from src.segmentation_handoff import build_category_candidates, validate_forecasts


class SegmentationHandoffTests(unittest.TestCase):
    def setUp(self):
        slugs = [slug for members in CATEGORY_GROUPS.values() for slug in members]
        self.categories = pd.DataFrame(
            {
                "category_id": range(1, len(slugs) + 2),
                "slug": [*slugs, "excluded"],
                "eligible": [*[True] * len(slugs), False],
                "r_max_pct": [*[1] * len(slugs), 0],
            }
        )
        self.segments = pd.DataFrame({"user_id": [1, 2], "segment_id": [1, 0]})
        self.rules = {"rate_grid_pct": [1, 2], "months": {"evaluation": ["2025-10", "2025-10"]}}

    def test_candidate_prior_keeps_legal_grid_and_ignores_held_out_months(self):
        categories = self.categories["category_id"]
        profile = pd.MultiIndex.from_product(
            [[0, 1], categories],
            names=[
                "segment_id",
                "category_id",
            ],
        ).to_frame(index=False)
        profile["category_name"] = profile["category_id"].astype(str)
        profile["n_clients"] = 1
        profile["total_spend_2024_rub"] = 0.0
        profile.loc[
            profile["segment_id"].eq(1) & profile["category_id"].eq(2), "total_spend_2024_rub"
        ] = 100
        panel = pd.DataFrame(
            {
                "user_id": [1, 1, 1],
                "month": ["2025-01", "2025-02", "2025-07"],
                "category_id": [2, 2, 2],
                "rate_pct": [1, 0, 1],
                "is_training_eligible": [True, True, True],
            }
        )
        candidates = build_category_candidates(
            panel,
            self.segments,
            profile,
            self.categories,
            self.rules,
            "2025-01",
            "2025-06",
        )
        self.assertEqual(len(candidates), 44)
        self.assertEqual(set(candidates["rate_pct"]), {1})
        self.assertTrue(
            candidates.loc[candidates["segment_id"].eq(0), "category_rank"].isna().all()
        )
        interesting = candidates.set_index(["segment_id", "category_id"]).loc[(1, 2)]
        self.assertEqual(interesting["category_rank"], 1)
        self.assertEqual(interesting["n_train_treated"], 1)
        self.assertEqual(interesting["n_train_control"], 1)
        self.assertFalse(interesting["has_local_support"])
        self.assertEqual(interesting["n_pooled_treated"], 1)
        self.assertEqual(interesting["support_hint"], "insufficient")

        pooled_panel = pd.concat(
            [
                panel,
                pd.DataFrame(
                    {
                        "user_id": range(100, 140),
                        "month": ["2025-02"] * 40,
                        "category_id": [2] * 40,
                        "rate_pct": [1] * 20 + [0] * 20,
                        "is_training_eligible": [True] * 40,
                    }
                ),
            ],
            ignore_index=True,
        )
        pooled_segments = pd.concat(
            [self.segments, pd.DataFrame({"user_id": range(100, 140), "segment_id": 0})],
            ignore_index=True,
        )
        pooled = build_category_candidates(
            pooled_panel,
            pooled_segments,
            profile,
            self.categories,
            self.rules,
            "2025-01",
            "2025-06",
        ).set_index(["segment_id", "category_id"])
        self.assertEqual(pooled.loc[(1, 2), "support_hint"], "category_rate")
        self.assertEqual(pooled.loc[(0, 2), "support_hint"], "local")
        self.assertEqual(pooled.loc[(1, 2), "n_pooled_treated"], 21)

    def test_ml2_forecast_validation_covers_all_users_rates_and_cutoff(self):
        cats = self.categories.iloc[:1].assign(r_max_pct=2)
        table = pd.MultiIndex.from_product(
            [[1, 2], ["2025-10"], [1], [1, 2]],
            names=["user_id", "month", "category_id", "rate_pct"],
        ).to_frame(index=False)
        table = table.assign(
            baseline_spend_rub=3.0,
            predicted_spend_rub=1.0,
            uplift_rub=-2.0,
            as_of="2025-10-01",
            n_treated_observations=4,
            n_control_observations=12,
            is_supported=False,
            fallback_level="unsupported",
            model_name="synthetic_fixture",
        )
        args = (self.segments, cats, self.rules, "2025-10-01")
        self.assertEqual(validate_forecasts(table, *args), 4)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            validate_forecasts(table.iloc[:-1], *args)
        with self.assertRaisesRegex(ValueError, "cutoff"):
            validate_forecasts(table.assign(as_of="2025-11-01"), *args)
        changed = table.copy()
        changed.loc[0, ["baseline_spend_rub", "uplift_rub"]] = [6.0, -5.0]
        with self.assertRaisesRegex(ValueError, "Baseline differs"):
            validate_forecasts(changed, *args)


if __name__ == "__main__":
    unittest.main()
