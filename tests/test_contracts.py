import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from scripts.generate_mock_data import generate


class MockContractsTest(unittest.TestCase):
    def test_forecast_and_optimizer_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generate(root)
            monthly = pd.read_parquet(root / "monthly_predictions.parquet")
            quarter = pd.read_parquet(root / "predictions.parquet")
            candidates = pd.read_parquet(root / "candidates.parquet")
            segments = pd.read_parquet(root / "segments.parquet")
            organic = pd.read_parquet(root / "organic_spend.parquet")
            rules = json.loads((root / "offer_rules.json").read_text())
            self.assertTrue(segments.user_id.is_unique)
            self.assertEqual(set(segments.user_id), set(organic.user_id))
            keys = ["segment_id", "category_id", "rate_pct"]
            self.assertFalse(monthly.duplicated(keys + ["month"]).any())
            self.assertTrue(monthly.groupby(keys).size().eq(3).all())
            self.assertEqual(set(monthly.month), {"2025-10", "2025-11", "2025-12"})
            self.assertTrue(monthly.loc[monthly.rate_pct == 0, "uplift_rub"].eq(0).all())
            money = ["baseline_spend_rub", "predicted_spend_rub", "uplift_rub"]
            pd.testing.assert_frame_equal(monthly.groupby(keys)[money].sum(),
                                          quarter.set_index(keys)[money].sort_index())
            budget = organic.organic_monthly_spend_validator_rub.sum() * 3 * rules["budget_share_of_organic_spend"]
            self.assertTrue(candidates.nominal_cost_rub.gt(budget).any())
            self.assertTrue(candidates.nominal_cost_rub.eq(0).any())
            self.assertTrue(candidates.incremental_profit_rub.gt(0).any())
            self.assertTrue(candidates.incremental_profit_rub.lt(0).any())
            self.assertTrue(set(segments.segment_id) - set(candidates.loc[candidates.is_candidate, "segment_id"]))
            self.assertTrue(candidates.rate_pct.le(candidates.r_max_pct).all())
            invalid = pd.read_csv(root / "invalid/rate_above_cap.csv", sep=";")
            categories = pd.read_csv(root / "categories.csv", sep=";")
            self.assertTrue(invalid.rate_pct.gt(invalid.category_id.map(categories.set_index("category_id").r_max_pct)).all())
            manifest = json.loads((root / "manifest.json").read_text())
            self.assertTrue(manifest["is_mock"])
            generate(root)
            self.assertEqual(manifest["files"], json.loads((root / "manifest.json").read_text())["files"])
