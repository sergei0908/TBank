"""Replay the fixed behavioral segmentation without fitting new customers."""

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.segmentation import BehavioralSegmentModel, fit_behavioral_model


class BehavioralModelTests(unittest.TestCase):
    def setUp(self):
        self.features = pd.DataFrame(
            {
                "user_id": pd.Series(range(7), dtype="int32"),
                "bank_segment": pd.Series(["mass"] * 7, dtype="string"),
                "has_transaction_history": [True] * 6 + [False],
                "avg_monthly_spend_rub": [1000, 1000, 5000, 5000, 20_000, 20_000, 0],
                "avg_transaction_rub": [100, 100, 500, 500, 2000, 2000, 0],
                "n_transactions": [10, 10, 30, 30, 80, 80, 0],
                "recency_days": [10, 10, 5, 5, 1, 1, None],
                "spend_std_rub": [100, 100, 500, 500, 2000, 2000, 0],
                "online_share": [0.1, 0.1, 0.5, 0.5, 0.9, 0.9, None],
                "category_entropy": [0.2, 0.2, 0.5, 0.5, 0.8, 0.8, 0],
                "category_1_share": [0.9, 0.9, 0.5, 0.5, 0.1, 0.1, 0],
                "category_2_share": [0.1, 0.1, 0.5, 0.5, 0.9, 0.9, 0],
            }
        )
        self.config = {
            "segmentation": {"n_clusters": 3, "candidate_clusters": [3], "min_group_size": 2}
        }

    def test_fixed_model_roundtrip_and_assignment_of_unseen_users(self):
        model, metrics = fit_behavioral_model(self.features, self.config)
        self.assertEqual(metrics["selection_mode"], "fixed")
        self.assertEqual(metrics["k"], 3)
        self.assertEqual(model.method, "kmeans")
        self.assertEqual(len(model.mean), 7)
        self.assertEqual(len(model.centers), 3)
        fitted = model.assign(self.features)
        self.assertEqual(fitted["segment_id"].tolist(), [1, 1, 2, 2, 3, 3, 0])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "segments.json"
            model.save(path)
            restored = BehavioralSegmentModel.load(path)
            pd.testing.assert_frame_equal(restored.assign(self.features), fitted)
            new = self.features.loc[[2, 6]].assign(user_id=[100, 101])
            self.assertEqual(restored.assign(new)["segment_id"].tolist(), [2, 0])

    def test_fixed_model_rejects_undersized_groups(self):
        self.config["segmentation"]["min_group_size"] = 3
        with self.assertRaisesRegex(ValueError, "did not pass minimum size"):
            fit_behavioral_model(self.features, self.config)


if __name__ == "__main__":
    unittest.main()
