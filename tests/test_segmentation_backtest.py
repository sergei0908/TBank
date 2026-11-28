"""Budget replay and held-out policy evaluation tests."""

import unittest

import pandas as pd

from src.segmentation_backtest import Policy, choose_offers, evaluate_policy, segment_variants


class SegmentationBacktestTests(unittest.TestCase):
    def test_solver_obeys_budget_category_and_segment_constraints(self):
        candidates = pd.DataFrame(
            [
                (1, 1, 1, 40, 55),
                (1, 1, 2, 60, 80),
                (2, 2, 1, 40, 55),
                (2, 3, 1, 0, -20),
            ],
            columns=[
                "segment_id",
                "category_id",
                "rate_pct",
                "nominal_cost_rub",
                "monthly_profit_rub",
            ],
        )
        selected = choose_offers(candidates.assign(r_max_pct=5), budget=80, cap=1)
        self.assertEqual(int(selected["monthly_profit_rub"].sum()), 110)
        self.assertEqual(int(selected["nominal_cost_rub"].sum()), 80)
        self.assertFalse(selected.duplicated(["segment_id", "category_id"]).any())
        self.assertTrue(selected.groupby("segment_id").size().le(1).all())

    def test_policy_counts_only_supported_heldout_actions(self):
        users = pd.Index(range(50), name="user_id")
        rows = []
        for user in users:
            rows.append(
                (
                    user,
                    "2025-08",
                    1,
                    10,
                    int(user < 25),
                    6.0 if user == 0 else (5.0 if user < 25 else 1.0),
                )
            )
            rows.append((user, "2025-08", 1, 11, int(user < 4), 1.0))
        holdout = pd.DataFrame(
            rows,
            columns=[
                "user_id",
                "month",
                "segment_id",
                "category_id",
                "rate_pct",
                "reward",
            ],
        )
        offers = pd.DataFrame(
            [
                (1, 10, 1, 4.0, 220.0, 200.0),
                (1, 11, 1, 4.0, 180.0, 200.0),
            ],
            columns=[
                "segment_id",
                "category_id",
                "rate_pct",
                "increment_rub",
                "nominal_cost_rub",
                "monthly_profit_rub",
            ],
        )
        controls = pd.Series(
            [1.0, 1.0],
            index=pd.MultiIndex.from_tuples(
                [(1, 10), (1, 11)], names=["segment_id", "category_id"]
            ),
        )
        stats, scores = evaluate_policy(holdout, Policy(offers, controls), users)
        self.assertEqual(stats["coverage"], 0.5)
        self.assertEqual(stats["matched_treated_rows"], 25)
        self.assertEqual(stats["match_ess"], 25.0)
        self.assertEqual(stats["profit_rub"], 202.0)
        self.assertEqual(scores.loc[0], 6.0)

    def test_hybrid_splits_one_parent_and_keeps_cold_start(self):
        users = pd.Series(range(131), dtype="int32")
        behavior = pd.DataFrame(
            {
                "user_id": users,
                "segment_id": pd.Series([1] * 130 + [0], dtype="int32"),
                "segment_name": pd.Series(["Behavior"] * 130 + ["Cold"], dtype="string"),
                "is_cold_start": [False] * 130 + [True],
            }
        )
        category = behavior.assign(
            segment_id=pd.Series([2] * 65 + [3] * 65 + [0], dtype="int32"),
            segment_name=pd.Series(["Auto"] * 65 + ["Dining"] * 65 + ["Cold"], dtype="string"),
        )
        variants = segment_variants(behavior, category)
        self.assertEqual(set(variants), {"behavior", "category", "hybrid_b1_c2", "hybrid_b1_c3"})
        hybrid = variants["hybrid_b1_c2"].set_index("user_id")
        self.assertEqual(int(hybrid.loc[0, "segment_id"]), 2)
        self.assertEqual(hybrid.loc[0, "segment_name"], "Auto")
        self.assertEqual(int(hybrid.loc[65, "segment_id"]), 1)
        self.assertEqual(int(hybrid.loc[130, "segment_id"]), 0)


if __name__ == "__main__":
    unittest.main()
