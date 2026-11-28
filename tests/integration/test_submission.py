"""Verify the file boundary independently from the segment optimizer."""

import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from scripts.generate_mock_data import generate
from src.economics import BASE
from src.optimizer import optimize_cashback
from src.validation import (
    CSV_COLUMNS,
    build_selected_offers,
    build_submission,
    export_submission,
    validate_submission,
)


class SubmissionTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = generate(Path(tmp.name))
        self.segments = pd.read_parquet(self.root / "segments.parquet")
        self.forecasts = pd.read_parquet(self.root / "user_predictions.parquet")
        self.ledger = pd.read_parquet(self.root / "organic_spend.parquet")
        self.categories = pd.read_csv(self.root / "categories.csv", sep=";")
        self.rules = json.loads((self.root / "offer_rules.json").read_text())
        candidates = pd.read_parquet(self.root / "candidates.parquet")
        self.recs, _ = optimize_cashback(candidates, self.ledger[BASE].sum() * 3 * 0.0025)
        self.sub = build_submission(self.recs, self.segments)
        # Complete a tiny self-contained raw dataset for the unmodified official checker.
        self.segments[["user_id"]].to_csv(self.root / "users.csv", sep=";", index=False)
        tx = self.ledger.rename(columns={BASE: "amount_rub"}).assign(ts="2024-01-01")
        tx["amount_rub"] *= 12
        tx.to_csv(self.root / "transactions.csv", sep=";", index=False)
        self.path = self.root / "submission.csv"

    def validate(self, sub):
        return validate_submission(sub, self.segments, self.categories, self.ledger, self.rules)

    def expand(self, recs):
        return build_selected_offers(
            recs, self.segments, self.forecasts, self.ledger, self.categories
        )

    def export(self, recs, mock=False):
        return export_submission(
            self.path,
            recs,
            self.segments,
            self.forecasts,
            self.ledger,
            self.categories,
            self.rules,
            self.root,
            manifest={"is_mock": mock},
        )

    def test_end_to_end(self):
        selected = self.expand(self.recs)
        pd.testing.assert_frame_equal(selected[CSV_COLUMNS], self.sub)
        report = self.export(self.recs)
        self.assertTrue(report["is_valid"], report["errors"])
        self.assertTrue(report["official_validator_passed"])
        self.assertIsNone(report["dashboard_consistency"])
        self.assertEqual(self.path.read_text().splitlines()[0], ";".join(CSV_COLUMNS))
        self.assertAlmostEqual(report["nominal_cost_rub"], self.recs.nominal_cost_rub.sum())
        self.assertFalse(self.validate(self.sub.iloc[1:])["segment_consistency"])

    def test_submission_size_is_advisory(self):
        for count in (299, 300):
            segments = pd.DataFrame({"user_id": range(count), "segment_id": 1})
            ledger = segments[["user_id"]].merge(self.categories[["category_id"]], how="cross")
            ledger["eligible"] = True
            ledger[BASE] = 0.0
            sub = segments[["user_id"]].assign(category_id=1, rate_pct=1)
            report = validate_submission(sub, segments, self.categories, ledger, self.rules)
            self.assertTrue(report["is_valid"], report["errors"])
            self.assertEqual(any("300" in w for w in report["warnings"]), count < 300)

    def test_recalculate_individual_economics(self):
        # Redistribute one month's spend between two clients; keep the segment total.
        pair = self.recs.iloc[0]
        members = self.segments.loc[self.segments.segment_id.eq(pair.segment_id), "user_id"]
        mask = (
            self.forecasts.user_id.isin(members)
            & self.forecasts.category_id.eq(pair.category_id)
            & self.forecasts.rate_pct.eq(pair.rate_pct)
            & self.forecasts.month.eq("2025-10")
        )
        for column in ("predicted_spend_rub", "uplift_rub"):
            self.forecasts.loc[mask, column] += [5.0, -5.0]
        selected = self.expand(self.recs)
        values = selected.loc[
            selected.user_id.isin(members) & selected.category_id.eq(pair.category_id),
            "predicted_spend_rub",
        ]
        self.assertAlmostEqual(abs(values.iloc[0] - values.iloc[1]), 10)
        with self.assertRaisesRegex(ValueError, "reconcile"):
            self.expand(self.recs.assign(nominal_cost_rub=0))
        self.forecasts = self.forecasts.drop(self.forecasts.index[mask][0])
        with self.assertRaisesRegex(ValueError, "Missing monthly forecast"):
            self.expand(self.recs)

    def test_empty_policy(self):
        empty = self.recs.iloc[:0]
        self.assertTrue(self.expand(empty).empty)
        report = self.export(empty)
        self.assertTrue(report["is_valid"], report["errors"])
        self.assertEqual(self.path.read_text(), "user_id;category_id;rate_pct\n")

    def test_invalid_csv(self):
        for data in [
            "user_id,category_id,rate_pct\n",
            "user_id;category_id;rate_pct;extra\n",
            "user_id;category_id;rate_pct\n1;1;1.0\n",
            "user_id;category_id;rate_pct\n1;1;1;2\n",
        ]:
            self.path.write_text(data)
            self.assertFalse(self.validate(self.path)["is_valid"])
        for field, value, check in [
            ("user_id", -1, "valid_user_ids"),
            ("category_id", 999, "valid_category_ids"),
            ("rate_pct", 4, "valid_rates"),
        ]:
            self.assertFalse(self.validate(self.sub.assign(**{field: value}))[check])
        self.assertFalse(self.validate(pd.concat([self.sub, self.sub]))["no_duplicate_pairs"])
        self.assertFalse(
            self.validate(self.sub.assign(category_id=1, rate_pct=10))["valid_category_rate_limits"]
        )
        self.rules["max_categories_per_client_month"] = 0
        self.assertFalse(self.validate(self.sub)["max_three_categories"])

    def test_independent_budget_boundary(self):
        self.ledger[BASE] = 1.0
        policy = pd.DataFrame({"user_id": self.segments.user_id, "category_id": 1, "rate_pct": 1})
        self.rules["budget_share_of_organic_spend"] = 0.005
        self.assertTrue(self.validate(policy)["budget_valid"])
        self.rules["budget_share_of_organic_spend"] = 0.004999999999
        self.assertFalse(self.validate(policy)["budget_valid"])
        self.ledger = self.ledger.iloc[1:]
        self.assertFalse(self.validate(policy)["is_valid"])

    def test_failed_checks_preserve_previous_file(self):
        self.path.write_text("previous export\n")
        with self.assertRaisesRegex(ValueError, "real-run"):
            self.export(self.recs, mock=True)
        official_rules = dict(self.rules, budget_share_of_organic_spend=0.0000001)
        (self.root / "offer_rules.json").write_text(json.dumps(official_rules))
        report = self.export(self.recs)
        self.assertFalse(report["is_valid"])
        self.assertFalse(report["official_validator_passed"])
        self.assertEqual(self.path.read_text(), "previous export\n")
