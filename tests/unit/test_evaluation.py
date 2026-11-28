import unittest

import pandas as pd

from src.evaluation import _score_policy, regression_metrics


class EvaluationTest(unittest.TestCase):
    def test_policy_value_represents_only_matched_layers(self):
        history = pd.DataFrame(
            {
                "user_id": range(50),
                "category_id": 9,
                "month": "2025-07",
                "segment_id": 1,
                "rate_pct": [1] * 10 + [0] * 40,
                "reward": [4.0] * 10 + [2.0] * 40,
                "x": [100.0] * 40 + [0.0] * 10,
                "activity_2024": [True] * 40 + [False] * 10,
            }
        )
        offers = pd.DataFrame(
            {
                "segment_id": [1],
                "category_id": [9],
                "rate_pct": [1],
                "nominal_cost_rub": [25.0],
            }
        )
        rows, metrics = _score_policy(history, offers)
        self.assertEqual(metrics["coverage"], 0.8)
        self.assertEqual(metrics["profit_rub"], 80.0)
        self.assertTrue(rows.loc[rows.user_id.ge(40), "score"].isna().all())
        self.assertIsNone(_score_policy(history, offers.assign(rate_pct=2))[1]["profit_rub"])

    def test_metrics_preserve_signed_bias_and_handle_zero_turnover(self):
        scores = regression_metrics(pd.Series([0.0, 0.0]), pd.Series([1.0, 3.0]))
        self.assertIsNone(scores["wape_pct"])
        self.assertEqual(scores["bias_rub"], 2.0)
        self.assertEqual(scores["mae_rub"], 2.0)
