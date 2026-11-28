"""Measure optimizer runtime on the generated contract fixture."""

import json
import platform
import statistics
import sys
import time
from pathlib import Path

import pandas as pd
import scipy

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import ROOT
from src.optimizer import optimize_cashback


def main() -> None:
    """Run five local solves and record the dataset identity and measured times."""
    mock = ROOT / "artifacts/mock"
    candidates = pd.read_parquet(mock / "candidates.parquet")
    ledger = pd.read_parquet(mock / "organic_spend.parquet")
    rules = json.loads((mock / "offer_rules.json").read_text())
    budget = (
        ledger.loc[ledger.eligible, "organic_monthly_spend_validator_rub"].sum()
        * rules["budget_share_of_organic_spend"]
        * rules["evaluation_horizon_months"]
    )
    timings = []
    for _ in range(5):
        start = time.perf_counter()
        selected, info = optimize_cashback(candidates, budget)
        timings.append(time.perf_counter() - start)
    result = {
        "benchmark": "optimizer",
        "is_mock": True,
        "fixture_id": json.loads((mock / "manifest.json").read_text())["run_id"],
        "platform": platform.system(),
        "architecture": platform.machine(),
        "python": platform.python_version(),
        "scipy": scipy.__version__,
        "n_candidates": len(candidates),
        "n_selected": len(selected),
        "is_optimal": info["is_optimal"],
        "seconds": timings,
        "median_seconds": statistics.median(timings),
    }
    (ROOT / "benchmarks/results.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
