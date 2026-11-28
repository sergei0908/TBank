"""Check economic calculations against an independently generated oracle."""

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from scripts.generate_mock_data import generate
from src.config import load_config
from src.economics import KEY, build_candidates


class EconomicsTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = generate(Path(temp.name))
        self.inputs = {
            name: pd.read_parquet(self.root / f"{name}.parquet")
            for name in ["predictions", "organic_spend", "segments"]
        }
        self.inputs["categories"] = pd.read_csv(self.root / "categories.csv", sep=";")
        self.config = load_config()
        self.config["paths"]["raw_data"] = self.root

    def test_all_reference_candidates(self) -> None:
        expected = (
            pd.read_parquet(self.root / "candidates.parquet")
            .sort_values(KEY)
            .reset_index(drop=True)
        )
        actual = (
            build_candidates(**self.inputs, config=self.config)
            .sort_values(KEY)
            .reset_index(drop=True)
        )
        self.assertEqual(len(actual), 30)
        expected["exclusion_reason"] = expected.exclusion_reason.astype("string")
        pd.testing.assert_frame_equal(actual, expected, check_dtype=False, check_like=True)

    def test_missing_ledger_row_is_not_zero_cost(self) -> None:
        self.inputs["organic_spend"] = self.inputs["organic_spend"].iloc[1:]
        with self.assertRaisesRegex(ValueError, "Incomplete budget ledger"):
            build_candidates(**self.inputs, config=self.config)

    def test_zero_forecast_undefined_roi_and_ineligible_category(self) -> None:
        self.inputs["categories"].loc[0, "eligible"] = 0
        forecasts = self.inputs["predictions"]
        forecasts["predicted_spend_rub"] = 0.0
        forecasts["uplift_rub"] = -forecasts.baseline_spend_rub
        actual = build_candidates(**self.inputs, config=self.config)
        self.assertFalse(actual.empty)
        self.assertFalse(actual.category_id.eq(self.inputs["categories"].category_id.iloc[0]).any())
        self.assertTrue(actual.roi_pct.isna().all())
        self.assertFalse(actual.is_candidate.any())
