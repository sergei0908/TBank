"""Integration checks for the contract 1.1 backend fixture."""

import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from scripts.generate_mock_data import generate


class MockContractsTest(unittest.TestCase):
    def test_mock_handoff(self) -> None:
        """Reconcile individual predictions, segment totals, budget and model profit."""
        with tempfile.TemporaryDirectory() as directory:
            root = generate(Path(directory))
            manifest = json.loads((root / "manifest.json").read_text())
            self.assertTrue(manifest["is_mock"])
            self.assertEqual(manifest["contract_version"], "1.1.0")

            def read(name):
                return pd.read_parquet(root / f"{name}.parquet")

            users = read("user_predictions")
            segments = read("segments")
            monthly = read("monthly_predictions")
            quarter = read("predictions")
            candidates = read("candidates")
            ledger = read("organic_spend")
            self.assertTrue(segments.user_id.is_unique)
            self.assertEqual(str(users.user_id.dtype), "int32")
            self.assertEqual(str(users.rate_pct.dtype), "int16")
            self.assertEqual(set(users.month), {"2025-10", "2025-11", "2025-12"})
            self.assertTrue(users.rate_pct.gt(0).all())
            self.assertTrue(users.uplift_rub.lt(0).any())
            self.assertTrue(users.uplift_rub.gt(0).any())
            self.assertFalse(
                users.duplicated(["user_id", "month", "category_id", "rate_pct"]).any()
            )
            cats = pd.read_csv(root / "categories.csv", sep=";").set_index("category_id")
            self.assertTrue(users.rate_pct.le(users.category_id.map(cats.r_max_pct)).all())
            self.assertTrue(
                (users.uplift_rub == users.predicted_spend_rub - users.baseline_spend_rub).all()
            )
            keys = ["segment_id", "category_id", "rate_pct"]
            money = ["baseline_spend_rub", "predicted_spend_rub", "uplift_rub"]
            joined = users.merge(segments, on="user_id", validate="many_to_one")
            expected = joined.groupby(keys + ["month"])[money].sum()
            actual = monthly[monthly.rate_pct.gt(0)].set_index(keys + ["month"]).sort_index()
            pd.testing.assert_frame_equal(expected, actual[money])
            self.assertTrue(monthly.loc[monthly.rate_pct.eq(0), "uplift_rub"].eq(0).all())
            pd.testing.assert_frame_equal(
                monthly.groupby(keys)[money].sum(), quarter.set_index(keys)[money].sort_index()
            )
            base = (
                ledger.merge(segments, on="user_id")
                .groupby(keys[:2])
                .organic_monthly_spend_validator_rub.sum()
            )
            result = candidates.join(base.rename("base"), on=keys[:2])
            self.assertTrue(
                (result.nominal_cost_rub == 3 * result.base * result.rate_pct / 100).all()
            )
            self.assertTrue(result.nominal_cost_rub.eq(0).any())
            self.assertTrue(result.nominal_cost_rub.gt(3 * 0.0025 * base.sum()).any())
            self.assertTrue(
                (
                    result.incremental_profit_rub
                    == result.m_c * result.uplift_rub - result.expected_cashback_cost_rub
                ).all()
            )
            self.assertFalse(result.is_supported.all())
            self.assertFalse(result.loc[~result.is_supported, "is_candidate"].any())
            self.assertTrue(
                set(segments.segment_id) - set(result.loc[result.is_candidate, "segment_id"])
            )
            invalid = pd.read_csv(root / "invalid/rate_above_cap.csv", sep=";")
            self.assertTrue(invalid.rate_pct.gt(invalid.category_id.map(cats.r_max_pct)).all())
            generate(root)
            self.assertEqual(
                manifest["files"], json.loads((root / "manifest.json").read_text())["files"]
            )
