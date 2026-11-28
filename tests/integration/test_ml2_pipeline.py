import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from scripts.run_training import file_entry, write_forecasts
from src.evaluation import bootstrap_quarter
from src.forecast import iter_user_predictions
from src.schemas import validate_predictions
from src.uplift import train_uplift_model

RULES = {"months": {"evaluation": ["2025-10", "2025-12"]}, "rate_grid_pct": [1, 2]}
PERIODS = {
    "organic_start": "2024-01",
    "organic_end": "2024-12",
    "train_start": "2025-01",
    "train_end": "2025-03",
    "history_end_exclusive": "2025-10-01",
    "forecast_start": "2025-10",
    "forecast_end": "2025-12",
}


class ML2PipelineTest(unittest.TestCase):
    def test_batches_validate_and_future_outcomes_cannot_change_predictions(self):
        segments = pd.DataFrame(
            {
                "user_id": range(81),
                "segment_id": [1] * 80 + [0],
                "is_cold_start": [False] * 80 + [True],
            }
        )
        months = ["2024-01", "2024-10", "2025-01", "2025-02", "2025-03", "2025-10"]
        panel = pd.DataFrame(
            [
                (
                    user,
                    month,
                    9,
                    0 if month.startswith("2024") else user % 2,
                    0.0
                    if user == 80
                    else 60.0 + user // 2 - 10 * (user % 2 if month.startswith("2025") else 0),
                )
                for user in range(81)
                for month in months
            ],
            columns=["user_id", "month", "category_id", "rate_pct", "spend_rub"],
        ).assign(eligible=True, is_training_eligible=True, n_transactions=1)
        categories = pd.DataFrame({"category_id": [9, 99], "eligible": [1, 0], "r_max_pct": [2, 2]})
        config = {
            "periods": PERIODS,
            "project": {"random_state": 42},
            "ml": {"adjustment": "cuped"},
        }
        first = train_uplift_model(panel, segments, config)[0]
        future = panel.month.eq("2025-10")
        panel.loc[future, "spend_rub"] = 1e10
        panel.loc[future, "rate_pct"] = 2
        second = train_uplift_model(panel, segments, config)[0]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "mock_user_predictions.parquet"
            batches = iter_user_predictions(
                first, None, segments, categories, config, rules=RULES, batch_size=13
            )
            monthly, quarter = write_forecasts(path, batches, segments, first)
            users = pd.read_parquet(path)
            reference = pd.concat(
                iter_user_predictions(
                    second,
                    None,
                    segments,
                    categories,
                    config,
                    rules=RULES,
                    batch_size=100,
                ),
                ignore_index=True,
            )
            pd.testing.assert_frame_equal(users, reference)
            self.assertEqual(len(users), 81 * 3 * 2)
            self.assertEqual(file_entry(path)["rows"], len(users))
            self.assertEqual(len(file_entry(path)["sha256"]), 64)
            self.assertEqual(set(users.rate_pct), {1, 2})
            self.assertTrue(users.query("user_id == 80").baseline_spend_rub.gt(0).all())
            self.assertFalse(users.query("rate_pct == 2").is_supported.any())
            self.assertTrue(users.query("user_id < 80 and rate_pct == 1").uplift_rub.lt(0).all())
            validate_predictions(
                users, monthly, quarter, segments, categories, RULES, "2025-10-01", first.name
            )
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                validate_predictions(
                    users.iloc[1:],
                    monthly,
                    quarter,
                    segments,
                    categories,
                    RULES,
                    "2025-10-01",
                    first.name,
                )
            damaged = users.assign(uplift_rub=0.0)
            with self.assertRaisesRegex(ValueError, "predicted spend or uplift"):
                validate_predictions(
                    damaged, monthly, quarter, segments, categories, RULES, "2025-10-01", first.name
                )
            interval = bootstrap_quarter(
                panel, first, segments, categories, config, RULES, quarter.copy(), 15
            )
            replay = bootstrap_quarter(
                panel, first, segments, categories, config, RULES, quarter.copy(), 15
            )
            pd.testing.assert_frame_equal(interval, replay)
            self.assertTrue(
                interval.query("segment_id == 1 and rate_pct == 1").uplift_ci_upper_rub.lt(0).all()
            )
