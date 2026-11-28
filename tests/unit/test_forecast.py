import unittest

import pandas as pd

from src.forecast import aggregate_predictions
from src.uplift import CONTROL, TREATED


class ForecastTest(unittest.TestCase):
    def test_quarter_counts_people_and_historical_support_once(self):
        rows = pd.DataFrame(
            [
                (user, month, 7, rate, 10.0, 10.0 - rate, -float(rate), True, "test")
                for user in [1, 2]
                for month in ["2025-10", "2025-11", "2025-12"]
                for rate in [1, 2]
            ],
            columns=[
                "user_id",
                "month",
                "category_id",
                "rate_pct",
                "baseline_spend_rub",
                "predicted_spend_rub",
                "uplift_rub",
                "is_supported",
                "model_name",
            ],
        )
        segments = pd.DataFrame({"user_id": [1, 2], "segment_id": [3, 3]})
        support = pd.DataFrame(
            {
                "segment_id": 3,
                "category_id": 7,
                "rate_pct": [0, 1, 2],
                TREATED: [0, 30, 31],
                CONTROL: [40, 35, 36],
            }
        )
        monthly, quarter = aggregate_predictions(rows, segments, support)
        self.assertEqual(len(monthly), 9)
        self.assertEqual(quarter.n_clients.tolist(), [2, 2, 2])
        self.assertEqual(quarter[TREATED].tolist(), [0, 30, 31])
        self.assertEqual(quarter[CONTROL].tolist(), [40, 35, 36])
        self.assertEqual(quarter.baseline_spend_rub.tolist(), [60.0] * 3)
        self.assertEqual(quarter.uplift_rub.tolist(), [0.0, -6.0, -12.0])
        self.assertEqual(str(quarter.rate_pct.dtype), "int16")
        self.assertEqual(str(quarter.segment_id.dtype), "int32")
        self.assertTrue(quarter.loc[quarter.rate_pct.gt(0), "uplift_std_error_rub"].isna().all())
