"""Generate deterministic backend fixtures described in CONTRACTS.md §15."""
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "hackathon_cashback"
MONTHS = ("2025-10", "2025-11", "2025-12")
MODEL = "demo_response"
# Monthly spend per customer and category for three synthetic segments.
SPEND = ((100, 0), (20000, 500), (200, 100))


def save_table(folder, name, rows, files):
    frame = pd.DataFrame(rows)
    for col in frame:
        if col.endswith("_rub") or col.endswith("_pct") and col not in ("rate_pct", "r_max_pct") or col == "m_c":
            frame[col] = frame[col].astype("float64")
        elif col in ("rate_pct", "r_max_pct"):
            frame[col] = frame[col].astype("int16")
        elif col.endswith("_id") or col.startswith("n_"):
            frame[col] = frame[col].astype("int32")
        elif frame[col].dtype == "object":
            frame[col] = frame[col].astype("string")
    path = folder / name
    if path.suffix == ".csv":
        frame.to_csv(path, sep=";", index=False)
    else:
        frame.to_parquet(path, index=False)
    files[name] = len(frame)


def generate(folder):
    folder.mkdir(parents=True, exist_ok=True)
    rules = json.loads((RAW / "offer_rules.json").read_text())
    catalog = pd.read_csv(RAW / "categories.csv", sep=";").set_index("category_id")
    categories = catalog.loc[[1, 5]].reset_index()
    segments, organic, monthly, quarterly, candidates = [], [], [], [], []
    for segment, amounts in enumerate(SPEND):
        users = [10001 + 2 * segment, 10002 + 2 * segment]
        for user in users:
            segments.append(dict(user_id=user, segment_id=segment, segment_name=f"Demo {segment}",
                                 bank_segment="demo", is_cold_start=False))
        for category, amount in zip(categories.itertuples(), amounts, strict=True):
            for user in users:
                organic.append(dict(user_id=user, category_id=category.category_id, eligible=True,
                                    organic_monthly_spend_model_rub=amount,
                                    organic_monthly_spend_validator_rub=amount))
            for pct in [0, *rules["rate_grid_pct"]]:
                if pct > category.r_max_pct:
                    continue
                # Segment 2 has no response. The zero-history category has future demand.
                base = max(amount, 50) * len(users)
                uplift = base * pct * 2 if segment != 2 else 0
                row = dict(segment_id=segment, category_id=category.category_id, rate_pct=pct,
                           n_clients=len(users), baseline_spend_rub=base, predicted_spend_rub=base+uplift,
                           uplift_rub=uplift, uplift_pct=100*uplift/base, n_treated_observations=12,
                           n_control_observations=24, is_supported=True, model_name=MODEL)
                monthly.extend(dict(row, month=month) for month in MONTHS)
                quarter = row.copy()
                for field in ("baseline_spend_rub", "predicted_spend_rub", "uplift_rub"):
                    quarter[field] *= len(MONTHS)
                for field in ("uplift_std_error_rub", "uplift_ci_lower_rub", "uplift_ci_upper_rub"):
                    quarter[field] = None
                quarterly.append(quarter)
                if pct:
                    payout = quarter["predicted_spend_rub"] * pct / 100
                    revenue = quarter["uplift_rub"] * category.m_c
                    profit = revenue - payout
                    candidates.append(dict(quarter, category_name=category.name, m_c=category.m_c,
                        eligible=True, r_max_pct=category.r_max_pct, nominal_cost_rub=amount*len(users)*3*pct/100,
                        expected_cashback_cost_rub=payout, incremental_revenue_rub=revenue,
                        incremental_profit_rub=profit, roi_pct=100*profit/payout, client_value_rub=payout,
                        risk_penalty_rub=0, score_rub=profit, is_candidate=profit > 0,
                        exclusion_reason=None if profit > 0 else "non_positive_profit"))

    files = {}
    for name, rows in (("segments.parquet", segments), ("organic_spend.parquet", organic),
                       ("monthly_predictions.parquet", monthly), ("predictions.parquet", quarterly),
                       ("candidates.parquet", candidates), ("categories.csv", categories)):
        save_table(folder, name, rows, files)
    (folder / "invalid").mkdir(exist_ok=True)
    save_table(folder, "invalid/rate_above_cap.csv",
               [dict(user_id=user, category_id=1, rate_pct=7) for user in (10001, 10002)], files)
    (folder / "offer_rules.json").write_text(json.dumps(rules, indent=2) + "\n")
    files["offer_rules.json"] = 1
    manifest = dict(contract_version="1.0.0", run_id="backend-mock-v1", is_mock=True,
                    created_at=datetime.now(timezone.utc).isoformat(), random_state=42,
                    git_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                    selected_model=MODEL, forecast_start=MONTHS[0], forecast_end=MONTHS[-1],
                    files={name: dict(rows=count, sha256=hashlib.sha256((folder/name).read_bytes()).hexdigest())
                           for name, count in files.items()})
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    destination = ROOT / "artifacts/mock"
    generate(destination)
    print(f"DEMO DATA — демонстрационные данные: {destination}")
