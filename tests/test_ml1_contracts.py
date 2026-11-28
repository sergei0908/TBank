"""Small contract fixtures for the ML1 data and segmentation pipeline."""
import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from src.features import build_features
from src.preprocessing import preprocess
from src.segmentation import build_profiles, fit_segments


class ML1ContractTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.raw = Path(temp.name)
        self.output = self.raw / "processed"
        inputs = {
            "users.csv": "user_id;segment;client_since_year\n1;mass;2024\n2;premium;2025\n",
            "categories.csv": (
                "category_id;slug;name;eligible;m_c;r_max_pct\n"
                "10;shop;Shop;1;0.03;5\n11;other;Other;0;0;0\n"
            ),
            "transactions.csv": (
                "tx_id;user_id;card_index;ts;category_id;amount_rub;cashback_rub;"
                "channel;merchant_city;merchant_id;error\n"
                "1;1;0;2024-01-01 10:00;10;1200;0;Online;ONLINE;1;\n"
                "2;1;0;2024-01-02 10:00;10;120;0;Chip;City;1;Bad PIN\n"
                "3;1;0;2024-01-03 10:00;10;-200;0;Chip;City;1;\n"
                "4;1;0;2024-02-01 10:00;11;500;0;Chip;City;1;\n"
                "5;1;0;2025-02-01 10:00;10;3000;0;Chip;City;1;\n"
                "6;1;0;2024-01-01 10:00;10;1200;0;Online;ONLINE;1;\n"
            ),
            "offers_log.csv": (
                "user_id;month;category_id;rate_pct\n1;2025-01;10;5\n2;2025-01;10;1\n"
            ),
            "offer_rules.json": json.dumps({
                "rate_grid_pct": [1, 5], "evaluation_horizon_months": 3,
                "budget_share_of_organic_spend": 0.0025,
            }),
        }
        for name, content in inputs.items():
            (self.raw / name).write_text(content, encoding="utf-8")

    def test_clean_panel_budget_and_history(self):
        report = preprocess(self.raw, self.output)
        panel = pd.read_parquet(self.output / "panel.parquet")
        clean = pd.read_parquet(self.output / "transactions_clean.parquet")
        ledger = pd.read_parquet(self.output / "organic_spend.parquet").set_index(
            ["user_id", "category_id"])
        self.assertEqual(len(panel), 2 * 21 * 2)
        self.assertFalse(panel.duplicated(["user_id", "month", "category_id"]).any())
        self.assertEqual(report["n_duplicates"], 1)
        self.assertEqual(len(clean), 4)
        self.assertEqual(ledger.loc[(1, 10), "organic_monthly_spend_model_rub"], 100)
        self.assertEqual(ledger.loc[(1, 10), "organic_monthly_spend_validator_rub"], 210)
        self.assertEqual(ledger.loc[(1, 11), "organic_monthly_spend_validator_rub"], 0)
        self.assertAlmostEqual(report["total_budget_rub"], 1.575)
        panel = panel.set_index(["user_id", "month", "category_id"])
        january = panel.loc[(1, "2024-01", 10)]
        self.assertEqual(january["spend_rub"], 1200)
        self.assertEqual(january["refund_rub"], 200)
        self.assertEqual(january["net_spend_rub"], 1000)
        with_offer = panel.loc[(1, "2025-01", 10)]
        self.assertTrue(with_offer["is_treated"])
        self.assertEqual(with_offer["spend_rub"], 0)
        self.assertEqual(with_offer["spend_lag_12_rub"], 1200)
        self.assertTrue(pd.isna(january["organic_monthly_spend_rub"]))
        february = panel.loc[(1, "2025-02", 10)]
        self.assertEqual(february["spend_lag_1_rub"], 0)
        self.assertEqual(february["previous_rate_pct"], 5)
        self.assertEqual(february["n_previous_offers"], 1)
        self.assertFalse(panel.loc[(2, "2025-01", 10), "is_training_eligible"])
        self.assertTrue(panel.loc[(2, "2025-02", 10), "is_training_eligible"])

    def test_feature_cutoff_and_segments(self):
        preprocess(self.raw, self.output)
        panel = pd.read_parquet(self.output / "panel.parquet")
        users = pd.read_csv(self.raw / "users.csv", sep=";", dtype={"user_id": "int32"})
        categories = pd.read_csv(self.raw / "categories.csv", sep=";", dtype={"category_id": "int32"})
        features = build_features(panel, users, "2025-01")
        changed = panel.copy()
        changed.loc[changed["month"].ge("2025-01"), "spend_rub"] = 99999
        pd.testing.assert_frame_equal(features, build_features(changed, users, "2025-01"))
        self.assertEqual(features.set_index("user_id").loc[1, "total_spend_rub"], 1700)
        self.assertTrue(pd.isna(features.set_index("user_id").loc[2, "recency_days"]))
        segments, metrics = fit_segments(features, {})
        again, _ = fit_segments(features, {})
        pd.testing.assert_frame_equal(segments, again)
        self.assertEqual(segments.set_index("user_id").loc[2, "segment_id"], 0)
        self.assertEqual(metrics["n_segments"], 2)
        profiles, category_profiles = build_profiles(panel, features, segments, categories)
        self.assertEqual(len(category_profiles), 4)
        self.assertEqual(profiles["n_clients"].sum(), 2)
        self.assertEqual(category_profiles["total_spend_2024_rub"].sum(), 1700)

    def test_duplicate_offer_key_is_rejected(self):
        path = self.raw / "offers_log.csv"
        with path.open("a", encoding="utf-8") as offers:
            offers.write("1;2025-01;10;1\n")
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            preprocess(self.raw, self.output)


if __name__ == "__main__":
    unittest.main()
