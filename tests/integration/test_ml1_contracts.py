"""Small contract fixtures for the ML1 data and segmentation pipeline."""
import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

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

    def test_parquet_contract_types(self):
        preprocess(self.raw, self.output)
        panel = pd.read_parquet(self.output / "panel.parquet")
        users = pd.read_csv(self.raw / "users.csv", sep=";", dtype={"user_id": "int32"})
        categories = pd.read_csv(self.raw / "categories.csv", sep=";", dtype={"category_id": "int32"})
        features = build_features(panel, users, "2025-01")
        segments, _ = fit_segments(features, {})
        profiles, category_profiles = build_profiles(panel, features, segments, categories)
        for name, table in (("user_features", features), ("segments", segments),
                            ("segment_profiles", profiles), ("segment_category_profiles", category_profiles)):
            table.to_parquet(self.output / f"{name}.parquet", index=False)

        i32, i16, i64 = pa.int32(), pa.int16(), pa.int64()
        string, money, flag = pa.string(), pa.float64(), pa.bool_()
        key = {"user_id": i32, "month": string, "category_id": i32}
        schemas = {
            "transactions_clean": {
                **key, "tx_id": i64, "card_index": i32, "amount_rub": money,
                "cashback_rub": money, "channel": string, "is_refund": flag,
            },
            "panel": {
                **key, "spend_rub": money, "refund_rub": money, "net_spend_rub": money,
                "n_transactions": i32, "n_refunds": i32, "avg_transaction_rub": money,
                "cashback_rub": money, "rate_pct": i16, "is_treated": flag, "m_c": money,
                "eligible": flag, "r_max_pct": i16, "is_training_eligible": flag,
                "spend_lag_1_rub": money, "spend_lag_3_rub": money, "spend_lag_12_rub": money,
                "spend_rolling_3_rub": money, "spend_rolling_6_rub": money,
                "n_transactions_lag_1": i32, "n_previous_offers": i32, "previous_rate_pct": i16,
                "organic_monthly_spend_rub": money, "category_share": money,
            },
            "organic_spend": {
                "user_id": i32, "category_id": i32, "organic_monthly_spend_model_rub": money,
                "organic_monthly_spend_validator_rub": money, "eligible": flag,
            },
            "user_features": {
                "user_id": i32, "bank_segment": string, "has_transaction_history": flag,
                "total_spend_rub": money, "avg_monthly_spend_rub": money, "avg_transaction_rub": money,
                "n_transactions": i32, "n_active_months": i32, "n_active_categories": i32,
                "spend_std_rub": money, "online_share": money, "refund_share": money,
                "category_entropy": money, "recency_days": i32,
                "category_10_share": money, "category_11_share": money,
            },
            "segments": {
                "user_id": i32, "segment_id": i32, "segment_name": string,
                "bank_segment": string, "is_cold_start": flag,
            },
            "segment_profiles": {
                "segment_id": i32, "segment_name": string, "n_clients": i32,
                "avg_monthly_spend_rub": money, "avg_transaction_rub": money,
                "avg_monthly_transactions": money, "avg_active_categories": money,
                "avg_online_share": money, "n_cold_start_clients": i32, "segment_description": string,
            },
            "segment_category_profiles": {
                "segment_id": i32, "category_id": i32, "category_name": string, "n_clients": i32,
                "n_active_clients": i32, "total_spend_2024_rub": money,
                "avg_monthly_spend_per_client_rub": money, "category_share": money,
                "n_transactions": i64,
            },
        }
        for artifact, required in schemas.items():
            schema = pq.read_schema(self.output / f"{artifact}.parquet")
            with self.subTest(artifact=artifact):
                for column, dtype in required.items():
                    self.assertEqual(schema.field(column).type, dtype, column)
        self.assertTrue(pa.types.is_timestamp(
            pq.read_schema(self.output / "transactions_clean.parquet").field("ts").type))

    def test_changes_in_target_month_leave_historical_features_unchanged(self):
        preprocess(self.raw, self.output)
        baseline = pd.read_parquet(self.output / "panel.parquet")
        path = self.raw / "transactions.csv"
        path.write_text(path.read_text(encoding="utf-8").replace("10;3000;0", "10;9900;0"),
                        encoding="utf-8")
        offers = self.raw / "offers_log.csv"
        with offers.open("a", encoding="utf-8") as stream:
            stream.write("1;2025-02;10;5\n")
        preprocess(self.raw, self.output)
        changed = pd.read_parquet(self.output / "panel.parquet")
        columns = [c for c in baseline.columns if c.startswith(("spend_lag_", "spend_rolling_"))]
        columns += ["n_transactions_lag_1", "n_previous_offers", "previous_rate_pct",
                    "organic_monthly_spend_rub", "category_share", "is_training_eligible"]
        at_target = baseline["month"].le("2025-02")
        pd.testing.assert_frame_equal(baseline.loc[at_target, columns], changed.loc[at_target, columns])
        target = changed.set_index(["user_id", "month", "category_id"])
        self.assertEqual(target.loc[(1, "2025-02", 10), "spend_rub"], 9900)
        self.assertEqual(target.loc[(1, "2025-03", 10), "spend_lag_1_rub"], 9900)
        self.assertEqual(target.loc[(1, "2025-03", 10), "previous_rate_pct"], 5)

    def test_duplicate_offer_key_is_rejected(self):
        path = self.raw / "offers_log.csv"
        with path.open("a", encoding="utf-8") as offers:
            offers.write("1;2025-01;10;1\n")
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            preprocess(self.raw, self.output)


if __name__ == "__main__":
    unittest.main()
