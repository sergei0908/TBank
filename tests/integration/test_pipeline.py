"""Check acceptance, publication and rollback boundaries for one decision run."""

import json
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from scripts.generate_mock_data import generate
from scripts.validate_artifacts import validate
from src.config import load_config
from src.pipeline import run_pipeline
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
        self.assertFalse((self.root / "final.csv").exists())
        self.assertFalse((result.parent / "submission.csv").exists())
        with self.assertRaisesRegex(ValueError, "mode"):
            run_pipeline(self.config, handoff=self.manifest)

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
