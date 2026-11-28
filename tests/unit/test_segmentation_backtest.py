"""Budget replay and held-out policy evaluation tests."""

import unittest

import pandas as pd

from src.segmentation_backtest import (
    Policy,
    choose_offers,
    compare_on_common_support,
    evaluate_policy,
    segment_variants,
)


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
        stats, scores = evaluate_policy(holdout, Policy(offers, controls))
        self.assertEqual(stats["coverage"], 0.5)
        self.assertEqual(stats["matched_treated_rows"], 25)
        self.assertEqual(stats["match_ess"], 25.0)
        self.assertEqual(stats["profit_rub"], 202.0)
        self.assertEqual(scores.loc[scores["user_id"].eq(0), "score"].sum(), 6.0)

    def test_policy_requires_both_arms_in_each_scored_month(self):
        rows = []
        for user in range(50):
            rows.extend(
                [
                    (user, "2025-08", 1, 10, int(user < 25), 5.0 if user < 25 else 1.0),
                    (user, "2025-09", 1, 10, 0, 1.0),
                    (user, "2025-10", 1, 10, 1, 5.0),
                ]
            )
        history = pd.DataFrame(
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
            {
                "segment_id": [1],
                "category_id": [10],
                "rate_pct": [1],
                "increment_rub": [4.0],
                "nominal_cost_rub": [30.0],
                "monthly_profit_rub": [200.0],
            }
        )
        controls = pd.Series(
            [1.0],
            index=pd.MultiIndex.from_tuples(
                [(1, 10)],
                names=["segment_id", "category_id"],
            ),
        )
        policy = Policy(offers, controls)
        stats, scores = evaluate_policy(history, policy)
        self.assertEqual(stats["supported_hist_rows"], 50)
        self.assertEqual(stats["profit_rub"], 200.0)
        self.assertEqual(stats["monthly_overlap"]["2025-09"]["strata_without_matched_treated"], 1)
        self.assertEqual(stats["monthly_overlap"]["2025-10"]["strata_without_controls"], 1)
        self.assertTrue(scores.loc[scores["month"].ne("2025-08"), "score"].isna().all())
        # The 50 treatment rows in October must not rescue a sparse August stratum.
        sparse = history.loc[history["month"].ne("2025-08") | history["user_id"].ge(24)]
        stats, scores = evaluate_policy(sparse, policy)
        self.assertIsNone(stats["profit_rub"])
        self.assertEqual(stats["supported_hist_rows"], 0)
        self.assertTrue(scores["score"].isna().all())

    def test_common_support_shares_rows_and_distinguishes_no_offer_from_missing(self):
        def rows(entries):
            return pd.DataFrame(
                [(user, "2025-08", 10, score) for user, score in entries],
                columns=["user_id", "month", "category_id", "score"],
            )

        comparison = compare_on_common_support(
            rows([(1, 7), (2, 25), (3, None), (4, 18)]),
            rows([(1, 3), (2, None), (3, 12), (5, 5)]),
            pd.Index(range(1, 6), name="user_id"),
        )
        self.assertEqual(comparison["intended_union_hist_rows"], 5)
        self.assertEqual(comparison["common_hist_rows"], 3)
        self.assertEqual(comparison["coverage"], 0.6)
        self.assertEqual(comparison["candidate_profit_rub"], 25)
        self.assertEqual(comparison["behavior_profit_rub"], 8)
        self.assertEqual(comparison["delta_vs_behavior_rub"], 17)

        missing = compare_on_common_support(
            rows([(1, 7)]), rows([(1, None)]), pd.Index([1], name="user_id")
        )
        self.assertEqual(missing["coverage"], 0)
        self.assertIsNone(missing["delta_vs_behavior_rub"])
        self.assertIsNone(missing["paired_95_ci_rub"])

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
