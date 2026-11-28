import unittest

import pandas as pd

from src.baseline import fit_baseline, organic_history


class BaselineTest(unittest.TestCase):
    def test_owned_season_and_cold_start_use_only_prior_period(self):
        panel = pd.DataFrame(
            [
                (1, 1, "2024-01", 40.0, 2),
                (1, 1, "2024-02", 0.0, 0),
                (2, 1, "2024-01", 0.0, 0),
                (2, 1, "2024-02", 0.0, 0),
                (2, 1, "2025-10", 999999.0, 10000),
            ],
            columns=["user_id", "category_id", "month", "spend_rub", "n_transactions"],
        )
        history = organic_history(panel, "2024-01", "2024-12")
        rows = history.enrich(
            pd.DataFrame(
                {
                    "user_id": [1, 2],
                    "category_id": 1,
                    "month": "2025-01",
                    "is_cold_start": [False, True],
                    "rate_pct": 10,
                    "spend_rub": 999999.0,
                }
            )
        )
        self.assertEqual(
            fit_baseline(rows, history, "same_month").predict(rows).tolist(), [40.0, 20.0]
        )
        self.assertEqual(
            fit_baseline(rows, history, "annual_mean").predict(rows).tolist(), [20.0, 20.0]
        )
