"""Verify the quarterly optimizer against exhaustive small scenarios."""

import itertools
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from scripts.generate_mock_data import generate
from src.optimizer import optimize_cashback


def table(options):
    rows = pd.DataFrame(
        options, columns=["segment_id", "category_id", "rate_pct", "nominal_cost_rub", "score_rub"]
    )
    return rows.assign(eligible=True, is_candidate=True, r_max_pct=10)


class OptimizerTest(unittest.TestCase):
    def test_matches_exhaustive_search(self):
        # Greedy takes the 6-ruble offer; two 5-ruble offers yield a higher total.
        options = [
            (0, 1, 1, 6, 12),
            (0, 1, 2, 5, 9),
            (1, 2, 1, 5, 9),
            (1, 3, 1, 0, 1),
            (1, 4, 1, 0, 2),
            (1, 5, 1, 0, 3),
        ]
        rows = table(options)
        original = rows.copy()
        for cap, budget in [(0, 10), (1, 5), (2, 10), (3, 10), (3, 0)]:
            with self.subTest(cap=cap, budget=budget):
                best = 0
                for n in range(len(options) + 1):
                    for subset in itertools.combinations(options, n):
                        if sum(x[3] for x in subset) > budget or len({x[:2] for x in subset}) != n:
                            continue
                        if any(sum(x[0] == g for x in subset) > cap for g in (0, 1)):
                            continue
                        best = max(best, sum(x[4] for x in subset))
                picked, info = optimize_cashback(rows, budget, cap)
                self.assertEqual(picked.score_rub.sum(), best)
                self.assertTrue(info["is_optimal"])
                self.assertLessEqual(picked.nominal_cost_rub.sum(), budget)
        pd.testing.assert_frame_equal(rows, original)

    def test_free_offer_cannot_displace_better_singleton(self):
        rows = table([(0, 1, 1, 0, 1), (0, 2, 1, 10, 100)])
        best = max(
            sum(rows.at[i, "score_rub"] for i in subset)
            for n in range(len(rows) + 1)
            for subset in itertools.combinations(rows.index, n)
            if len(subset) <= 1 and sum(rows.at[i, "nominal_cost_rub"] for i in subset) <= 10
        )
        picked, info = optimize_cashback(rows, 10, 1)
        self.assertEqual(picked.score_rub.sum(), best)
        self.assertEqual(info["optimizer"], "milp")
        self.assertTrue(info["is_optimal"])
        inferior = SimpleNamespace(x=np.array([1, 0]), status=1, message="time limit", mip_gap=0.2)
        with patch("src.optimizer.milp", return_value=inferior):
            picked, info = optimize_cashback(rows, 10, 1)
        self.assertEqual(picked.category_id.tolist(), [2])
        self.assertEqual(info["objective_value"], best)
        self.assertEqual(info["optimizer"], "greedy")
        self.assertFalse(info["is_optimal"])
        self.assertIsNone(info["mip_gap"])

    def test_fallback_and_budget_precision(self):
        rows = table([(0, 1, 1, 0.1, 2), (1, 2, 2, 0.2, 3), (0, 3, 1, 0, 1)])
        invalid = SimpleNamespace(x=np.ones(3), status=0, message="solver tolerance", mip_gap=0)
        with patch("src.optimizer.milp", return_value=invalid):
            picked, info = optimize_cashback(rows, 0.299999999)
            self.assertEqual(info["optimizer"], "greedy")
            self.assertFalse(info["is_optimal"])
            self.assertLessEqual(picked.nominal_cost_rub.sum(), 0.299999999)
        with patch("src.optimizer.milp", side_effect=RuntimeError("solver failure")):
            picked, info = optimize_cashback(rows, 0.3)
            self.assertEqual(len(picked), 3)
            self.assertFalse(info["is_optimal"])

    def test_timeout_with_feasible_incumbent(self):
        rows = table([(0, 1, 1, 6, 12), (0, 1, 2, 5, 9), (1, 2, 1, 5, 9)])
        limited = SimpleNamespace(
            x=np.array([0, 1, 1]), status=1, message="time limit", mip_gap=0.2
        )
        with patch("src.optimizer.milp", return_value=limited):
            picked, info = optimize_cashback(rows, 10)
            self.assertEqual(picked.score_rub.sum(), 18)
            self.assertEqual(info["optimizer"], "milp")
            self.assertFalse(info["is_optimal"])
            self.assertEqual(info["mip_gap"], 0.2)

    def test_legality_and_alternative_objective(self):
        rows = table([(0, i, r, 1, 10) for i, r in enumerate([1, 2, 3, 4, 10, 5])])
        rows.loc[0, "eligible"] = False
        rows.loc[1, "is_candidate"] = False
        rows.loc[4, "r_max_pct"] = 5
        rows["scenario"] = [1, 1, -1, 1, 1, 7]
        picked, info = optimize_cashback(rows, 10, objective_column="scenario")
        self.assertEqual(picked.category_id.tolist(), [5])
        self.assertEqual(info["objective_value"], 7)
        empty, _ = optimize_cashback(rows.iloc[:0], 0)
        self.assertEqual(
            empty.columns.tolist(), rows.columns.tolist() + ["is_selected", "selection_reason"]
        )

    def test_real_fixture_interface(self):
        with tempfile.TemporaryDirectory() as directory:
            root = generate(Path(directory))
            candidates = pd.read_parquet(root / "candidates.parquet")
            ledger = pd.read_parquet(root / "organic_spend.parquet")
            budget = ledger.organic_monthly_spend_validator_rub.sum() * 3 * 0.0025
            picked, info = optimize_cashback(candidates, budget)
            self.assertTrue(info["is_optimal"])
            self.assertGreater(info["objective_value"], 0)
            self.assertTrue(picked.is_candidate.all())
            self.assertFalse(picked.duplicated(["segment_id", "category_id"]).any())
            self.assertTrue(picked.groupby("segment_id").size().le(3).all())
