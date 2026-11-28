"""Generate the synthetic backend integration dataset for contract 1.1."""

import hashlib
import json
import logging
import os
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

# Direct script invocation places scripts/ rather than the project root on sys.path.
if __package__ in (None, ""):
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import ROOT, load_config

LOG = logging.getLogger(__name__)
SPEND = ((100, 0), (20000, 500), (200, 100))
MODEL = "demo_response"


def _tables(categories, rates, months, cutoff):
    segments, organic, users, monthly, quarterly, candidates = [], [], [], [], [], []
    for group, amounts in enumerate(SPEND):
        members = [group * 2 + 1, group * 2 + 2]
        segments.extend(
            dict(
                user_id=u,
                segment_id=group,
                segment_name=f"Demo {group}",
                bank_segment="demo",
                is_cold_start=False,
            )
            for u in members
        )
        for cat, amount in zip(categories.itertuples(), amounts, strict=True):
            organic.extend(
                dict(
                    user_id=u,
                    category_id=cat.category_id,
                    organic_monthly_spend_model_rub=float(amount),
                    organic_monthly_spend_validator_rub=float(amount),
                    eligible=True,
                )
                for u in members
            )
            for pct in [0, *rates]:
                if pct > cat.r_max_pct:
                    continue
                base = float(max(amount, 50))
                uplift = -base * pct / 100 if group == 2 else base * pct * 2
                supported = not (group == 1 and pct == cat.r_max_pct)
                common = dict(
                    category_id=cat.category_id,
                    rate_pct=pct,
                    n_treated_observations=12 if supported else 1,
                    n_control_observations=24,
                    is_supported=supported,
                    model_name=MODEL,
                )
                if pct:
                    users.extend(
                        dict(
                            common,
                            user_id=u,
                            month=m,
                            baseline_spend_rub=base,
                            predicted_spend_rub=base + uplift,
                            uplift_rub=uplift,
                            as_of=cutoff,
                            fallback_level="direct" if supported else "unsupported",
                        )
                        for u in members
                        for m in months
                    )
                segment = dict(
                    common,
                    segment_id=group,
                    n_clients=len(members),
                    baseline_spend_rub=base * len(members),
                    predicted_spend_rub=(base + uplift) * len(members),
                    uplift_rub=uplift * len(members),
                    uplift_pct=100 * uplift / base,
                )
                monthly.extend(dict(segment, month=m) for m in months)
                quarter = segment.copy()
                for key in ("baseline_spend_rub", "predicted_spend_rub", "uplift_rub"):
                    quarter[key] *= len(months)
                for key in ("uplift_std_error_rub", "uplift_ci_lower_rub", "uplift_ci_upper_rub"):
                    quarter[key] = float("nan")
                quarterly.append(quarter)
                if pct:
                    revenue = quarter["uplift_rub"] * cat.m_c
                    payout = quarter["predicted_spend_rub"] * pct / 100
                    profit = revenue - payout
                    reason = (
                        "unsupported"
                        if not supported
                        else "non_positive_profit"
                        if profit <= 0
                        else None
                    )
                    candidates.append(
                        dict(
                            quarter,
                            category_name=cat.name,
                            m_c=cat.m_c,
                            eligible=True,
                            r_max_pct=cat.r_max_pct,
                            nominal_cost_rub=amount * len(members) * len(months) * pct / 100,
                            incremental_revenue_rub=revenue,
                            expected_cashback_cost_rub=payout,
                            incremental_profit_rub=profit,
                            roi_pct=profit * 100 / payout,
                            client_value_rub=payout,
                            risk_penalty_rub=0.0,
                            score_rub=profit,
                            is_candidate=reason is None,
                            exclusion_reason=reason,
                        )
                    )
    return dict(
        segments=segments,
        organic_spend=organic,
        user_predictions=users,
        monthly_predictions=monthly,
        predictions=quarterly,
        candidates=candidates,
    )


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate(folder: Path) -> Path:
    """Write synthetic artifacts to the mock directory and publish the manifest last."""
    config = load_config()
    raw = ROOT / config["paths"]["raw_data"]
    periods = config["periods"]
    cutoff = (date.fromisoformat(periods["history_end_exclusive"]) - timedelta(days=1)).isoformat()
    months = pd.period_range(periods["forecast_start"], periods["forecast_end"], freq="M").astype(
        str
    )
    rules = json.loads((raw / "offer_rules.json").read_text())
    categories = (
        pd.read_csv(raw / "categories.csv", sep=";")
        .set_index("category_id")
        .loc[[1, 5]]
        .reset_index()
    )
    tables = _tables(categories, rules["rate_grid_pct"], months, periods["history_end_exclusive"])
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder) as temp:
        stage = Path(temp)
        counts = {}
        for name, rows in tables.items():
            df = pd.DataFrame(rows)
            for col in df:
                if col in (
                    "user_id",
                    "segment_id",
                    "category_id",
                    "n_clients",
                    "n_treated_observations",
                    "n_control_observations",
                ):
                    df[col] = df[col].astype("int32")
                elif col in ("rate_pct", "r_max_pct"):
                    df[col] = df[col].astype("int16")
            filename = f"{name}.parquet"
            df.to_parquet(stage / filename, index=False)
            counts[filename] = len(df)
        categories.to_csv(stage / "categories.csv", sep=";", index=False)
        (stage / "offer_rules.json").write_bytes((raw / "offer_rules.json").read_bytes())
        (stage / "invalid").mkdir()
        (stage / "invalid/rate_above_cap.csv").write_text(
            "user_id;category_id;rate_pct\n1;1;7\n2;1;7\n"
        )
        counts.update(
            {
                "categories.csv": len(categories),
                "offer_rules.json": 1,
                "invalid/rate_above_cap.csv": 2,
            }
        )
        files = {
            name: dict(rows=count, sha256=_hash(stage / name)) for name, count in counts.items()
        }
        commit = (
            os.environ.get("TBANK_REVISION")
            or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        )
        manifest = dict(
            contract_version=config["project"]["contract_version"],
            is_mock=True,
            run_id="mock-" + files["candidates.parquet"]["sha256"][:16],
            created_at=datetime.now(timezone.utc).isoformat(),
            git_commit=commit,
            raw_data_hash=_hash(raw / "categories.csv"),
            config_hash=_hash(ROOT / "configs/config.yaml"),
            model_id=MODEL,
            selected_model=MODEL,
            segmentation_id="demo_segments",
            random_state=config["project"]["random_state"],
            history_end=cutoff,
            forecast_start=months[0],
            forecast_end=months[-1],
            files=files,
        )
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        (folder / "invalid").mkdir(exist_ok=True)
        for name in [*files, "manifest.json"]:
            (stage / name).replace(folder / name)
    LOG.info(
        "DEMO DATA — %s, %d candidates, %s", manifest["run_id"], len(tables["candidates"]), folder
    )
    return folder


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    generate(ROOT / load_config()["paths"]["artifacts"] / "mock")
