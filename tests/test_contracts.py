import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from scripts.generate_mock_data import generate


class MockContractsTest(unittest.TestCase):
    def test_quarterly_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            root = generate(Path(directory))
            segments = pd.read_parquet(root / "segments.parquet")
            ledger = pd.read_parquet(root / "budget_ledger.parquet")
            pred = pd.read_parquet(root / "predictions.parquet")
            candidates = pd.read_parquet(root / "candidates.parquet")
            cats = pd.read_parquet(root / "categories.parquet").set_index("category_id")
            self.assertIn("0001", segments.user_id.tolist())
            self.assertTrue(segments.user_id.is_unique)
            self.assertEqual(set(pred.user_id), set(segments.user_id))
            self.assertFalse(pred.duplicated(["user_id", "month", "category_id", "rate_pct"]).any())
            self.assertEqual(set(pred.month), {"2025-10", "2025-11", "2025-12"})
            self.assertTrue(pred.rate_pct.gt(0).all())
            self.assertTrue(pred.rate_pct.le(pred.category_id.map(cats.r_max_pct)).all())
            self.assertTrue(pred.groupby(["user_id", "month", "category_id"]).mu0_rub.nunique().eq(1).all())
            self.assertTrue((pred.uplift_rub == pred.mur_rub - pred.mu0_rub).all())
            self.assertTrue((pred.expected_cashback_rub == pred.mur_rub * pred.rate_pct / 100).all())
            self.assertTrue((ledger.positive_2024_rub / 12 == ledger.base_month_rub).all())
            keys = ["segment_id", "category_id", "rate_pct"]
            joined = pred.merge(segments, validate="many_to_one", on="user_id")
            totals = joined.groupby(keys)[["uplift_rub", "expected_cashback_rub"]].sum()
            actual = candidates.set_index(keys).sort_index()
            pd.testing.assert_frame_equal(totals, actual[totals.columns])
            base = ledger.merge(segments, on="user_id").groupby(keys[:2]).base_month_rub.sum()
            expected = candidates.join(base.rename("base"), on=keys[:2])
            self.assertTrue((expected.budget_cost_rub == expected.base * 3 * expected.rate_pct / 100).all())
            self.assertTrue((expected.profit_hat_rub == expected.uplift_rub * expected.category_id.map(cats.m_c)
                             - expected.expected_cashback_rub).all())
            self.assertTrue((expected.decision_value_rub == expected.profit_hat_rub).all())
            self.assertTrue(expected.budget_cost_rub.eq(0).any())
            self.assertTrue(expected.budget_cost_rub.gt(ledger.base_month_rub.sum() * 3 * .0025).any())
            self.assertTrue(expected.profit_hat_rub.gt(0).any())
            self.assertTrue(expected.groupby("segment_id").profit_hat_rub.max().lt(0).any())
            invalid = pd.read_csv(root / "invalid/rate_above_cap.csv", sep=";", dtype={"category_id": str})
            self.assertTrue(invalid.rate_pct.gt(invalid.category_id.map(cats.r_max_pct)).all())
            self.assertTrue(json.loads((root / "manifest.json").read_text())["is_fixture"])
            self.assertEqual(root, generate(Path(directory)))
