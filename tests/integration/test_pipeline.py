"""Check acceptance, publication and rollback boundaries for one decision run."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from scripts.generate_mock_data import generate
from scripts.validate_artifacts import validate
from src.config import load_config
from src.pipeline import _reconcile_budget, run_pipeline
from src.storage import digest


class DecisionPipelineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = load_config()
        self.config["paths"].update(
            artifacts=str(self.root / "artifacts"), submission=str(self.root / "final.csv")
        )
        self.mock = generate(self.root / "artifacts/mock")
        self.manifest = self.mock / "manifest.json"

    def update_table(self, name, change):
        path = self.mock / f"{name}.parquet"
        frame = change(pd.read_parquet(path))
        frame.to_parquet(path, index=False)
        meta = json.loads(self.manifest.read_text())
        meta["files"][path.name] = dict(rows=len(frame), sha256=digest(path))
        self.manifest.write_text(json.dumps(meta))

    def test_repeatable_balanced_snapshot(self):
        result = run_pipeline(self.config, mock=True)
        validate(result)
        validate(self.mock / "decision/manifest.json")
        self.assertEqual(result, run_pipeline(self.config, mock=True))
        summary = json.loads((result.parent / "budget_summary.json").read_text())
        self.assertEqual(summary["n_selected_offers"], 3)
        self.assertEqual(summary["n_submission_rows"], 6)
        self.assertEqual(summary["nominal_cost_rub"], 36)
        self.assertAlmostEqual(summary["incremental_profit_rub"], 138)
        self.assertAlmostEqual(summary["total_score_rub"], 138)
        self.assertAlmostEqual(summary["service_score_rub"], 173.1)
        self.assertFalse((self.root / "final.csv").exists())
        self.assertFalse((result.parent / "submission.csv").exists())
        with self.assertRaisesRegex(ValueError, "mode"):
            run_pipeline(self.config, handoff=self.manifest)

    def test_scenario_preserves_official_result_and_budget(self):
        first = run_pipeline(self.config, mock=True)
        pointer = self.mock / "decision/manifest.json"
        original = pointer.read_bytes()
        scenario = run_pipeline(self.config, mock=True, exclude_categories=(1, 5))
        self.assertEqual(original, pointer.read_bytes())
        validate(scenario)
        summary = json.loads((scenario.parent / "budget_summary.json").read_text())
        regular = json.loads((first.parent / "budget_summary.json").read_text())
        self.assertEqual(summary["total_budget_rub"], regular["total_budget_rub"])
        self.assertEqual(summary["n_submission_rows"], 0)
        self.assertTrue(
            json.loads((scenario.parent / "validation_report.json").read_text())[
                "dashboard_consistency"
            ]
        )
        self.assertEqual(json.loads(scenario.read_text())["excluded_category_ids"], [1, 5])

    def test_dashboard_mismatch_blocks_publication(self):
        from src.pipeline import _summary

        def wrong_summary(*args):
            return dict(_summary(*args), coverage_pct=0)

        with patch("src.pipeline._summary", side_effect=wrong_summary):
            with self.assertRaisesRegex(ValueError, "coverage_pct"):
                run_pipeline(self.config, mock=True)
        self.assertFalse((self.mock / "decision/manifest.json").exists())

    def test_archive_requires_explicit_inclusive_date(self):
        self.update_table("user_predictions", lambda f: f.assign(as_of="2025-09-30"))
        with self.assertRaisesRegex(ValueError, "cutoff"):
            run_pipeline(self.config, mock=True)
        validate(run_pipeline(self.config, mock=True, legacy_inclusive_as_of=True))

    def test_unknown_budget_category_preserves_snapshot(self):
        previous = run_pipeline(self.config, mock=True)
        pointer = self.mock / "decision/manifest.json"
        old = pointer.read_bytes()
        self.update_table(
            "organic_spend",
            lambda f: pd.concat(
                [f, f.iloc[:1].assign(category_id=999, organic_monthly_spend_validator_rub=100)]
            ),
        )
        with patch("src.pipeline.optimize_cashback", side_effect=AssertionError("reached solver")):
            with self.assertRaisesRegex(ValueError, "999"):
                run_pipeline(self.config, mock=True)
        self.assertEqual(pointer.read_bytes(), old)
        validate(previous)

    def test_budget_grid_and_flags(self):
        path = self.mock / "categories.csv"
        cats = pd.read_csv(path, sep=";")
        disallowed = cats.iloc[:1].assign(category_id=998, eligible=0)
        pd.concat([cats, disallowed]).to_csv(path, sep=";", index=False)
        meta = json.loads(self.manifest.read_text())
        meta["files"][path.name].update(rows=len(cats) + 1, sha256=digest(path))
        self.manifest.write_text(json.dumps(meta))
        original = pd.read_parquet(self.mock / "organic_spend.parquet")
        for frame, problem in [
            (pd.concat([original, original.iloc[:1].assign(category_id=998)]), "998"),
            (original.assign(eligible=False), "Invalid budget ledger"),
            (original.iloc[1:], "Missing budget ledger pair"),
            (pd.concat([original, original.iloc[:1]]), "Invalid budget ledger"),
            (original.assign(user_id=999), "999"),
            (original.assign(organic_monthly_spend_validator_rub=float("inf")), "Invalid budget"),
            (original.assign(organic_monthly_spend_validator_rub=-1), "Invalid budget"),
        ]:
            with self.subTest(problem=problem):
                self.update_table("organic_spend", lambda _: frame)
                with self.assertRaisesRegex(ValueError, problem):
                    run_pipeline(self.config, mock=True)
        original.loc[original.user_id.eq(1), "organic_monthly_spend_validator_rub"] = 0
        self.update_table("organic_spend", lambda _: original)
        result = run_pipeline(self.config, mock=True)
        summary = json.loads((result.parent / "budget_summary.json").read_text())
        report = json.loads((result.parent / "validation_report.json").read_text())
        for field in ("total_budget_rub", "nominal_cost_rub"):
            self.assertEqual(summary[field], report[field])

    def test_budget_reconciliation_precision(self):
        report = dict(total_budget_rub=100, nominal_cost_rub=10, budget_valid=True)
        for field in ("total_budget_rub", "nominal_cost_rub"):
            summary = dict(report)
            summary[field] += 0.0000009
            _reconcile_budget(summary, report)
            self.assertTrue(summary["is_budget_valid"])
            summary[field] += 0.0000002
            with self.assertRaisesRegex(ValueError, field):
                _reconcile_budget(summary, report)
        with self.assertRaisesRegex(ValueError, "budget exceeded"):
            _reconcile_budget(report, dict(report, budget_valid=False))

    def test_interrupted_publication_reads_one_snapshot(self):
        first = run_pipeline(self.config, mock=True)
        destination = self.mock / "decision"
        pointer = destination / "manifest.json"
        old_pointer = pointer.read_bytes()
        names = ("preview.csv", "budget_summary.json")
        old = {name: digest(first.parent / name) for name in names}
        self.update_table(
            "organic_spend", lambda f: f.assign(organic_monthly_spend_validator_rub=100.0)
        )
        replace = os.replace

        def interrupt(source, target):
            if target == destination / "budget_summary.json":
                raise OSError("interrupted publication")
            replace(source, target)

        with patch("src.storage.os.replace", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "interrupted publication"):
                run_pipeline(self.config, mock=True)
        self.assertEqual(pointer.read_bytes(), old_pointer)
        self.assertNotEqual(digest(destination / names[0]), old[names[0]])
        self.assertEqual(digest(destination / names[1]), old[names[1]])
        validate(pointer)
        for name in names:
            self.assertEqual(
                digest(destination / json.loads(old_pointer)["snapshot_path"] / name), old[name]
            )

        second = run_pipeline(self.config, mock=True)
        validate(pointer)
        current = destination / json.loads(pointer.read_text())["snapshot_path"]
        self.assertEqual(current, second.parent)
        for name in names:
            self.assertNotEqual(digest(current / name), old[name])
            self.assertEqual(digest(current / name), digest(destination / name))

    def test_incomplete_grid_preserves_last_result(self):
        previous = run_pipeline(self.config, mock=True)
        old = (self.mock / "decision/manifest.json").read_bytes()
        self.update_table("user_predictions", lambda f: f.iloc[1:])
        with self.assertRaisesRegex(ValueError, "grid"):
            run_pipeline(self.config, mock=True)
        self.assertEqual(old, (self.mock / "decision/manifest.json").read_bytes())
        validate(previous)

    def test_wrong_quarterly_totals(self):
        def change(frame):
            frame["baseline_spend_rub"] += 1
            frame["predicted_spend_rub"] += 1
            return frame

        self.update_table("predictions", change)
        with self.assertRaisesRegex(ValueError, "quarterly"):
            run_pipeline(self.config, mock=True)

    def test_mixed_version_or_corrupted_input(self):
        meta = json.loads(self.manifest.read_text())
        meta["files"]["segments.parquet"]["sha256"] = "wrong"
        self.manifest.write_text(json.dumps(meta))
        with self.assertRaisesRegex(ValueError, "checksum"):
            run_pipeline(self.config, mock=True)

    def test_final_path_with_isolated_raw_dataset(self):
        # Simulate producer/consumer interfaces in an isolated test, including the
        # unmodified official validator. No test file leaves the temporary directory.
        segments = pd.read_parquet(self.mock / "segments.parquet")
        segments[["user_id"]].to_csv(self.mock / "users.csv", sep=";", index=False)
        ledger = pd.read_parquet(self.mock / "organic_spend.parquet")
        ledger.assign(
            ts="2024-01-01", amount_rub=ledger.organic_monthly_spend_validator_rub * 12
        ).to_csv(self.mock / "transactions.csv", sep=";", index=False)
        self.config["paths"].update(raw_data=str(self.mock), processed_data=str(self.mock))
        real = self.root / "delivery"
        self.mock.rename(real)
        self.config["paths"].update(raw_data=str(real), processed_data=str(real))
        source = real / "manifest.json"
        meta = json.loads(source.read_text())
        meta["is_mock"] = False
        source.write_text(json.dumps(meta))
        result = run_pipeline(self.config, handoff=source)
        validate(result)
        report = json.loads((result.parent / "validation_report.json").read_text())
        self.assertTrue(report["official_validator_passed"])
        self.assertEqual(
            (result.parent / "submission.csv").read_bytes(), (self.root / "final.csv").read_bytes()
        )
