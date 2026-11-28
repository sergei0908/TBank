"""Export the approved decision as static, aggregate dashboard data."""

import json

import pandas as pd

from scripts.validate_artifacts import validate
from src.config import ROOT
from src.optimizer import optimize_cashback

SITE = ROOT / "dashboard/site"
KEY = ["segment_id", "category_id", "rate_pct"]


def build() -> None:
    """Verify the approved snapshot and compute the displayed MILP scenarios."""
    artifacts = ROOT / "artifacts"
    approved = json.loads((ROOT / "docs/final_decision_manifest.json").read_text())
    snap = artifacts / "runs" / approved["run_id"]
    validate(snap / "manifest.json")
    manifest = json.loads((snap / "manifest.json").read_text())
    if manifest["files"] != approved["files"]:
        raise ValueError("Snapshot differs from the approved decision")
    summary = json.loads((snap / "budget_summary.json").read_text())
    candidates = pd.read_parquet(snap / "candidates.parquet")
    eligible = candidates[candidates.is_candidate].copy()
    eligible["key"] = eligible[KEY].astype(str).agg("-".join, axis=1)
    monthly = pd.read_parquet(snap / "monthly_predictions.parquet")
    eligible_months = monthly.merge(eligible[KEY + ["key"]], on=KEY)
    segments = pd.read_parquet(artifacts / "segment_profiles.parquet")
    predictions = pd.read_parquet(snap / "predictions.parquet")
    groups = predictions.groupby("segment_id").is_supported.agg(["size", "sum"])
    segments = segments.join(groups, on="segment_id")
    selected = (
        pd.read_parquet(snap / "recommendations.parquet")[KEY].astype(str).agg("-".join, axis=1)
    )
    scenarios = {}
    for percent in (5, 10, 20, 50, 100):
        for cap in (1, 2, 3):
            rows, info = optimize_cashback(
                eligible, summary["total_budget_rub"] * percent / 100, cap
            )
            scenarios[f"{percent}-{cap}"] = rows.key.tolist()
            if not info["is_optimal"]:
                raise ValueError("Scenario has no proven optimum")
    if set(scenarios["100-3"]) != set(selected):
        raise ValueError("Base scenario does not match the final policy")
    cols = KEY + [
        "key",
        "category_name",
        "nominal_cost_rub",
        "incremental_profit_rub",
        "expected_cashback_cost_rub",
        "incremental_revenue_rub",
        "uplift_rub",
        "n_clients",
    ]
    data = dict(
        run=manifest["run_id"],
        model=manifest["selected_model"],
        summary=summary,
        validation=json.loads((snap / "validation_report.json").read_text()),
        candidates=len(candidates),
        scenarios=scenarios,
        selected=selected.tolist(),
        offers=eligible[cols].to_dict("records"),
        groups=segments.to_dict("records"),
        months=eligible_months[
            ["key", "month", "baseline_spend_rub", "predicted_spend_rub"]
        ].to_dict("records"),
    )
    (SITE / "data.js").write_text(
        "const DATA = "
        + json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        + ";\n",
        encoding="utf-8",
    )
    (SITE / "submission.csv").write_bytes((snap / "submission.csv").read_bytes())


if __name__ == "__main__":
    build()
