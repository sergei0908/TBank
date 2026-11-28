import unittest

import numpy as np
import pandas as pd

from src.uplift import cuped_coefficients, fit_response, response_inputs


class UpliftTest(unittest.TestCase):
    def test_activity_matching_rejects_unbalanced_and_preserves_negative_effect(self):
        frame = pd.DataFrame(
            [
                (
                    user,
                    month,
                    1,
                    category,
                    user >= 40,
                    1 if user % 2 else 0,
                    float(user // 2 + 1) + (1000.0 if category == 2 and user % 2 else 0.0),
                    False,
                )
                for user in range(80)
                for month in ["2025-01", "2025-02", "2025-03"]
                for category in (1, 2)
            ],
            columns=[
                "user_id",
                "month",
                "segment_id",
                "category_id",
                "activity_2024",
                "rate_pct",
                "x",
                "is_cold_start",
            ],
        )
        frame["spend_rub"] = 50.0 + 2 * frame.x - frame.rate_pct * 5
        # Each layer has only 20 distinct clients per arm, even though rows are repeated.
        inputs = response_inputs(frame, cuped_coefficients(frame))
        self.assertTrue(inputs.n_treated_clients.eq(20).all())
        self.assertTrue(inputs.n_treated_observations.eq(60).all())
        self.assertFalse(inputs.supported.any())
        frame["activity_2024"] = True
        inputs = response_inputs(frame, cuped_coefficients(frame))
        response, _ = fit_response(inputs, "count", 50, "cuped")
        self.assertEqual(response.is_supported.tolist(), [True, False])
        np.testing.assert_allclose(response.effect, [-5.0, 0.0])

    def test_activity_layers_are_never_used_as_each_others_controls(self):
        frame = pd.DataFrame(
            {
                "user_id": [1, 2],
                "month": "2025-01",
                "category_id": 9,
                "segment_id": 1,
                "activity_2024": [False, True],
                "rate_pct": [0, 1],
                "x": [0.0, 100.0],
                "is_cold_start": False,
                "spend_rub": [0.0, 500.0],
            }
        )
        self.assertTrue(response_inputs(frame, cuped_coefficients(frame)).empty)
