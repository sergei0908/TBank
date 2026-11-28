"""Checks for category grouping, portable inference and export contracts."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from src.category_segmentation import (
    CATEGORY_GROUPS,
    CategorySegmentModel,
    fit_category_segments,
    group_profiles,
    make_category_groups,
)


class CategorySegmentationTests(unittest.TestCase):
    def setUp(self):
        slugs = [slug for group in CATEGORY_GROUPS.values() for slug in group]
        self.categories = pd.DataFrame(
            {
                "category_id": np.arange(1, len(slugs) + 2, dtype=np.int32),
                "slug": [*slugs, "excluded"],
                "eligible": [*[True] * len(slugs), False],
            }
        )
        self.features = pd.DataFrame(
            {
                "user_id": np.arange(7, dtype=np.int32),
                "bank_segment": pd.Series(["mass"] * 7, dtype="string"),
                **{
                    f"category_{category}_share": np.zeros(7)
                    for category in self.categories["category_id"]
                },
            }
        )
        self.features.loc[:2, "category_1_share"] = 0.9
        self.features.loc[3:5, "category_4_share"] = 0.8
        self.features.loc[6, f"category_{len(slugs) + 1}_share"] = 1
        self.features.drop(columns=f"category_{len(slugs) + 1}_share", inplace=True)

    def test_group_partition_matches_eligible_catalog(self):
        groups = make_category_groups(self.categories)
        members = [category for ids in groups.values() for category in ids]
        self.assertEqual(len(members), 22)
        self.assertEqual(
            set(members), set(self.categories.loc[self.categories["eligible"], "category_id"])
        )
        with self.assertRaisesRegex(ValueError, "exactly one"):
            make_category_groups(self.categories.iloc[1:])

    def test_model_roundtrip_and_new_client_assignment(self):
        model, metrics = fit_category_segments(
            self.features,
            self.categories,
            candidate_clusters=(2,),
            min_group_size=2,
            half_year_features=(self.features, self.features.sample(frac=1, random_state=13)),
        )
        original = model.assign(self.features)
        self.assertEqual(metrics["temporal_ari"], 1)
        self.assertEqual(metrics["n_segments"], 3)
        self.assertEqual(original.loc[0, "segment_name"], "Повседневные покупки")
        self.assertEqual(original.loc[3, "segment_name"], "Авто и платные дороги")
        self.assertEqual(original.loc[6, "segment_id"], 0)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "model.json"
            model.save(path)
            restored = CategorySegmentModel.load(path)
            pd.testing.assert_frame_equal(original, restored.assign(self.features))
            new_client = self.features.loc[[0]].copy()
            new_client["user_id"] = 100
            new_client["bank_segment"] = "premium"
            assigned = restored.assign(new_client)
            self.assertEqual(assigned.loc[0, "user_id"], 100)
            self.assertEqual(assigned.loc[0, "segment_id"], original.loc[0, "segment_id"])
            self.assertEqual(assigned.loc[0, "bank_segment"], "premium")
            parquet = Path(directory) / "segments.parquet"
            original.to_parquet(parquet, index=False)
            self.assertEqual(
                pq.read_schema(parquet).remove_metadata(),
                pa.schema(
                    [
                        ("user_id", pa.int32()),
                        ("segment_id", pa.int32()),
                        ("segment_name", pa.string()),
                        ("bank_segment", pa.string()),
                        ("is_cold_start", pa.bool_()),
                    ]
                ),
            )

    def test_group_profile_shares_exclude_ineligible_spend(self):
        rows = pd.DataFrame(
            {
                "segment_id": [1, 1, 1, 2, 2],
                "category_id": [1, 4, 23, 1, 4],
                "total_spend_2024_rub": [80.0, 20.0, 900.0, 30.0, 70.0],
            }
        )
        profiles = group_profiles(rows, make_category_groups(self.categories))
        everyday = profiles.set_index(["segment_id", "category_group"]).loc[
            (1, "Повседневные покупки")
        ]
        self.assertAlmostEqual(everyday["eligible_spend_share"], 0.8)
        self.assertAlmostEqual(everyday["population_spend_share"], 0.55)
        self.assertAlmostEqual(everyday["share_difference"], 0.25)

    def test_invalid_eligible_shares_are_rejected(self):
        model, _ = fit_category_segments(
            self.features,
            self.categories,
            candidate_clusters=(2,),
            min_group_size=2,
        )
        invalid = self.features.copy()
        invalid.loc[0, "category_2_share"] = -0.1
        with self.assertRaisesRegex(ValueError, "nonnegative"):
            model.assign(invalid)


if __name__ == "__main__":
    unittest.main()
