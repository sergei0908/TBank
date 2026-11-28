import unittest
from types import SimpleNamespace

import pandas as pd

from src.baseline import OrganicHistory
from src.forecast import (
    BASELINE_ONLY,
    aggregate_predictions,
    finish_aggregation,
    iter_user_predictions,
    monthly_partial,
    support_metadata,
)
from src.segmentation_handoff import allowed_rates
from src.uplift import CONTROL, TREATED


class ForecastTest(unittest.TestCase):
    def test_quarter_counts_people_and_historical_support_once(self):
        rows = pd.DataFrame(
            [
                (user, month, 7, rate, 10.0, 10.0 - rate, -float(rate), True, "test", "direct")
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
                "fallback_level",
            ],
        )
        segments = pd.DataFrame({"user_id": [1, 2], "segment_id": [3, 3]})
        support = pd.DataFrame(
            {
                "segment_id": 3,
                "category_id": 7,
                "rate_pct": [0, 1, 2],
                "active_layer_eligible": [False, True, True],
                "share_inactive_clients": [0.0, 0.0, 0.0],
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

    def test_supported_active_layer_admits_ten_percent_but_rejects_forty_percent(self):
        segments = pd.DataFrame(
            {
                "user_id": range(20),
                "segment_id": [1] * 10 + [2] * 10,
                "is_cold_start": False,
            }
        )
        pairs = pd.MultiIndex.from_product(
            [segments.user_id, [7, 22]], names=["user_id", "category_id"]
        )
        active = pairs.get_level_values("user_id").isin([*range(9), *range(10, 16)])
        annual = pd.Series(active.astype(float), index=pairs, name="x")
        history = OrganicHistory(
            annual=annual,
            seasonal=pd.Series(
                dtype=float,
                index=pd.MultiIndex.from_tuples(
                    [],
                    names=["user_id", "category_id", "calendar_month"],
                ),
                name="seasonal",
            ),
            frequency=pd.Series(dtype=float, name="frequency"),
            category_prior=pd.Series(dtype=float),
        )
        control_index = pd.MultiIndex.from_product(
            [[1, 2], [7, 22]], names=["segment_id", "category_id"]
        )
        response = control_index.to_frame(index=False).assign(
            rate_pct=1,
            activity_2024=True,
            is_supported=True,
            **{TREATED: 30, CONTROL: 35},
        )

        def predict(rows):
            effect = rows.activity_2024.astype(float) * 5.0
            return rows.assign(
                baseline_spend_rub=100.0,
                predicted_spend_rub=100.0 + effect,
                uplift_rub=effect,
                is_supported=rows.activity_2024,
                fallback_level=rows.activity_2024.map({True: "direct", False: "unsupported"}),
                model_name="statistical_uplift",
                **{TREATED: 30, CONTROL: 35},
            )

        model = SimpleNamespace(
            baseline=SimpleNamespace(history=history),
            predict=predict,
            response=response,
            control_counts=pd.Series(35, index=control_index),
        )
        categories = pd.DataFrame({"category_id": [7, 22], "eligible": True, "r_max_pct": 1})
        rules = {"rate_grid_pct": [1]}
        config = {
            "periods": {
                "forecast_start": "2025-10",
                "forecast_end": "2025-12",
                "history_end_exclusive": "2025-10-01",
            }
        }
        batches = list(
            iter_user_predictions(
                model,
                None,
                segments,
                categories,
                config,
                rules=rules,
                batch_size=3,
            )
        )
        users = pd.concat(batches)
        admitted = users.query("user_id == 9 and category_id == 7")
        rejected = users.query("user_id >= 16 and category_id == 7")
        self.assertTrue(admitted.fallback_level.eq(BASELINE_ONLY).all())
        self.assertTrue(admitted.is_supported.all())
        self.assertTrue(admitted.predicted_spend_rub.eq(100).all())
        self.assertTrue(admitted.uplift_rub.eq(0).all())
        self.assertFalse(rejected.is_supported.any())
        metadata = support_metadata(model, segments, allowed_rates(categories, rules))
        monthly, quarter, diagnostic = finish_aggregation(
            [monthly_partial(batch, segments) for batch in batches], metadata
        )
        ordinary = quarter.query("category_id == 7 and rate_pct == 1")
        self.assertEqual(ordinary.is_supported.tolist(), [True, False])
        self.assertEqual(ordinary.n_clients.tolist(), [10, 10])
        self.assertEqual(ordinary.baseline_spend_rub.tolist(), [3000.0, 3000.0])
        self.assertEqual(ordinary.predicted_spend_rub.tolist(), [3135.0, 3090.0])
        self.assertFalse(monthly.query("category_id == 22 and rate_pct == 1").is_supported.any())
        self.assertTrue(
            diagnostic.query("category_id == 22").exclusion_reason.eq("heavy_tail_screen").all()
        )
        self.assertEqual(
            diagnostic.query("category_id == 7").share_unsupported_clients.tolist(), [0.1, 0.4]
        )
