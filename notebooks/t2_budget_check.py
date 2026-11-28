"""T2 (analyst): independent budget check against the pipeline.

Independent of src/ code: reads raw CSV directly and applies the rule of
the official check_submission.py (2024, amount > 0, eligible categories,
error rows NOT excluded, divisor 12) -> budget = share * 3 * sum.

Run from the repository root:
    python notebooks/t2_budget_check.py
Optional:
    --data hackathon_cashback            folder with raw CSV
    --pipeline-json artifacts/data_quality.json
    --pipeline-budget 383128.15          if the JSON is not available locally
Output: artifacts/analytics/economics_validation.json
"""

import argparse
import json
from pathlib import Path

import pandas as pd

TOLERANCE_RUB = 1.0


def independent_budget(data_dir: Path) -> tuple[float, float, float]:
    rules = json.loads((data_dir / "offer_rules.json").read_text(encoding="utf-8"))
    cats = pd.read_csv(data_dir / "categories.csv", sep=";")
    eligible = set(cats.loc[cats["eligible"] == 1, "category_id"])
    tx = pd.read_csv(
        data_dir / "transactions.csv",
        sep=";",
        usecols=["ts", "amount_rub", "category_id"],
        dtype={"ts": "string", "amount_rub": "float64", "category_id": "float64"},
    )
    base = tx[(tx["ts"] < "2025-01-01") & (tx["amount_rub"] > 0) & tx["category_id"].isin(eligible)]
    monthly_base = float(base["amount_rub"].sum()) / 12.0
    share = float(rules["budget_share_of_organic_spend"])
    horizon = int(rules["evaluation_horizon_months"])
    return share * horizon * monthly_base, monthly_base, share


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, default=Path("hackathon_cashback"))
    p.add_argument("--pipeline-json", type=Path, default=Path("artifacts/data_quality.json"))
    p.add_argument("--pipeline-budget", type=float, default=None)
    p.add_argument(
        "--out", type=Path, default=Path("artifacts/analytics/economics_validation.json")
    )
    a = p.parse_args()

    budget, monthly_base, share = independent_budget(a.data)
    warnings = []

    pipeline = a.pipeline_budget
    if pipeline is None and a.pipeline_json.exists():
        pipeline = json.loads(a.pipeline_json.read_text(encoding="utf-8")).get("total_budget_rub")
    if pipeline is None:
        warnings.append(f"pipeline budget not found ({a.pipeline_json}); comparison skipped")

    diff = None if pipeline is None else round(budget - float(pipeline), 6)
    matches = None if diff is None else abs(diff) < TOLERANCE_RUB

    result = {
        "independent_budget_rub": round(budget, 2),
        "pipeline_budget_rub": None if pipeline is None else round(float(pipeline), 2),
        "budget_difference_rub": diff,
        "budget_matches": matches,
        "nominal_cost_verified": None,
        "expected_cashback_verified": None,
        "incremental_profit_verified": None,
        "segment_consistency_verified": None,
        "baseline_comparison_verified": None,
        "warnings": warnings
        + [
            f"budget rule: {share:.4%} x 3 months x monthly organic base "
            f"{monthly_base:,.2f} RUB (2024, amount>0, eligible, error rows included, /12)",
            "T7 fields stay null until recommendations.parquet and submission.csv exist",
        ],
    }
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"independent budget: {budget:,.2f} RUB")
    print(f"pipeline budget:    {'—' if pipeline is None else f'{float(pipeline):,.2f} RUB'}")
    print(f"difference:         {'—' if diff is None else f'{diff:,.6f} RUB'}  matches={matches}")
    print(f"saved: {a.out}")


if __name__ == "__main__":
    main()
