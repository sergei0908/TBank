"""Quarterly client assignments, reconciliation and submission validation."""

import csv
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from .config import ROOT, load_config
from .economics import BASE

PAIR = ["user_id", "category_id"]
CSV_COLUMNS = [*PAIR, "rate_pct"]
GROUP = ["segment_id", "category_id"]
SPEND = ["baseline_spend_rub", "predicted_spend_rub", "uplift_rub"]
MONEY = [
    *SPEND,
    "nominal_cost_rub",
    "expected_cashback_cost_rub",
    "incremental_revenue_rub",
    "incremental_profit_rub",
]
CHECKS = (
    "valid_user_ids",
    "valid_category_ids",
    "valid_rates",
    "valid_category_rate_limits",
    "no_duplicate_pairs",
    "max_three_categories",
    "segment_consistency",
    "budget_valid",
)


def _unique(frame, columns):
    if frame[columns].isna().any().any() or frame.duplicated(columns).any():
        raise ValueError(f"Duplicate or missing key: {columns}")


def _assignments(recommendations, segments):
    _unique(segments, ["user_id"])
    _unique(recommendations, GROUP)
    if (
        segments.segment_id.isna().any()
        or not recommendations.segment_id.isin(segments.segment_id).all()
    ):
        raise ValueError("Missing segment assignment or unknown recommended segment")
    frame = segments[["user_id", "segment_id"]].merge(
        recommendations[[*GROUP, "rate_pct"]], on="segment_id"
    )
    return frame.sort_values(PAIR).reset_index(drop=True)


def build_submission(recommendations: pd.DataFrame, segments: pd.DataFrame) -> pd.DataFrame:
    """Expand the fixed quarterly segment policy to the sorted three-column CSV schema."""
    return _assignments(recommendations, segments)[CSV_COLUMNS]


def build_selected_offers(
    recommendations: pd.DataFrame,
    segments: pd.DataFrame,
    user_predictions: pd.DataFrame,
    organic_spend: pd.DataFrame,
    categories: pd.DataFrame,
) -> pd.DataFrame:
    """Calculate each client's quarterly economics and reconcile all sums to the segment."""
    offers = _assignments(recommendations, segments)
    group_sizes = segments.groupby("segment_id").size()
    if (
        not recommendations.n_clients.eq(recommendations.segment_id.map(group_sizes))
        .fillna(False)
        .all()
    ):
        raise ValueError("Segment membership disagrees with recommendation client counts")
    periods = load_config()["periods"]
    months = pd.period_range(periods["forecast_start"], periods["forecast_end"], freq="M").astype(
        str
    )
    keys = [*CSV_COLUMNS, "month"]
    _unique(user_predictions, keys)
    if not user_predictions.month.isin(months).all():
        raise ValueError("Unexpected forecast month outside the evaluation quarter")
    _unique(organic_spend, PAIR)
    _unique(categories, ["category_id"])
    forecasts = offers.merge(pd.DataFrame({"month": months}), how="cross").merge(
        user_predictions[keys + SPEND], on=keys, how="left", validate="one_to_one"
    )
    if not np.isfinite(forecasts[SPEND].to_numpy(dtype=float)).all():
        raise ValueError("Missing monthly forecast or non-finite spend")
    if (forecasts[SPEND[:2]] < 0).any().any() or not np.allclose(
        forecasts.uplift_rub,
        forecasts.predicted_spend_rub - forecasts.baseline_spend_rub,
        rtol=1e-10,
        atol=1e-8,
    ):
        raise ValueError("Invalid client forecast or uplift")
    amounts = forecasts.groupby(CSV_COLUMNS, as_index=False)[SPEND].sum()
    result = (
        offers.merge(amounts, on=CSV_COLUMNS, validate="one_to_one")
        .merge(organic_spend[PAIR + [BASE]], how="left", on=PAIR, validate="one_to_one")
        .merge(
            categories[["category_id", "m_c"]], how="left", on="category_id", validate="many_to_one"
        )
    )
    if (
        not np.isfinite(result[[BASE, "m_c"]].to_numpy(dtype=float)).all()
        or result[BASE].lt(0).any()
    ):
        raise ValueError("Missing or invalid client budget base or category margin")
    rate = result.rate_pct.astype(float) / 100
    result["nominal_cost_rub"] = result[BASE] * len(months) * rate
    result["expected_cashback_cost_rub"] = result.predicted_spend_rub * rate
    result["incremental_revenue_rub"] = result.uplift_rub * result.m_c
    result["incremental_profit_rub"] = (
        result.incremental_revenue_rub - result.expected_cashback_cost_rub
    )
    totals = result.groupby(GROUP)[MONEY].sum().sort_index()
    expected = recommendations.set_index(GROUP)[MONEY].sort_index()
    if not totals.index.equals(expected.index) or not np.allclose(
        totals.to_numpy(dtype=float), expected.to_numpy(dtype=float), rtol=1e-10, atol=1e-8
    ):
        raise ValueError("Selected client economics do not reconcile with segment recommendations")
    return (
        result[["user_id", "category_id", "segment_id", "rate_pct", *MONEY]]
        .sort_values(PAIR)
        .reset_index(drop=True)
    )


def validate_dashboard_totals(stage: Path, csv_name: str, summary: dict) -> None:
    """Reconcile the dashboard's serialized client detail, CSV, coverage and campaign KPIs."""
    offers = pd.read_parquet(stage / "selected_offers.parquet")
    segments = pd.read_parquet(stage / "segments.parquet")
    csv_rows = _parse_submission(stage / csv_name)
    if not offers[CSV_COLUMNS].astype("int64").equals(csv_rows):
        raise ValueError("Dashboard assignments differ from submission")
    totals = {column: float(offers[column].sum()) for column in MONEY}
    totals["incremental_spend_rub"] = totals.pop("uplift_rub")
    cost = totals["expected_cashback_cost_rub"]
    clients = offers.user_id.nunique()
    totals.update(
        n_submission_rows=len(offers),
        n_clients_total=len(segments),
        n_clients_covered=clients,
        n_segments_total=segments.segment_id.nunique(),
        n_segments_covered=offers.segment_id.nunique(),
        n_selected_offers=len(offers[GROUP].drop_duplicates()),
        coverage_pct=100 * clients / len(segments) if len(segments) else None,
        roi_pct=100 * totals["incremental_profit_rub"] / cost if cost else None,
    )
    for key, actual in totals.items():
        expected = summary[key]
        if actual is None and expected is None:
            continue
        if (
            actual is None
            or expected is None
            or not np.isclose(actual, expected, atol=1e-6, rtol=1e-12)
        ):
            raise ValueError(f"Dashboard KPI mismatch for {key}: {actual} vs {expected}")


def _parse_submission(source):
    if isinstance(source, pd.DataFrame):
        if source.columns.tolist() != CSV_COLUMNS:
            raise ValueError("Expected exact columns user_id;category_id;rate_pct")
        records = source.itertuples(index=False, name=None)
        return _integer_records(records)
    with Path(source).open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, delimiter=";", strict=True)
        if next(reader, None) != CSV_COLUMNS:
            raise ValueError("Expected exact header user_id;category_id;rate_pct")
        return _integer_records(reader)


def _integer_records(records):
    parsed = []
    for index, row in enumerate(records, start=2):
        if len(row) != 3 or not all(re.fullmatch(r"-?[0-9]+", str(value)) for value in row):
            raise ValueError(f"Invalid integer or column count on row {index}")
        parsed.append(tuple(map(int, row)))
    return pd.DataFrame(parsed, columns=CSV_COLUMNS, dtype="int64")


def validate_submission(
    submission: pd.DataFrame | Path | str,
    segments: pd.DataFrame,
    categories: pd.DataFrame,
    organic_spend: pd.DataFrame,
    rules: dict,
) -> dict:
    """Check the file or frame against reference tables; external checks stay pending (None)."""
    report = dict.fromkeys(
        (
            *CHECKS,
            "official_validator_passed",
            "official_validator_exit_code",
            "prediction_aggregation_consistency",
            "selected_offers_consistency",
            "dashboard_consistency",
        )
    )
    report.update(is_valid=False, n_submission_rows=None, errors=[], warnings=[])
    try:
        sub = _parse_submission(submission)
        report["n_submission_rows"] = len(sub)
        if len(sub) < 300:
            report["warnings"].append(
                f"В submission {len(sub)} строк. В презентации кейса указан минимум 300; "
                "PM уточняет применимость требования у организаторов."
            )
        _unique(segments, ["user_id"])
        _unique(categories, ["category_id"])
        _unique(organic_spend, PAIR)
        if segments.segment_id.isna().any() or not categories.eligible.isin([0, 1]).all():
            raise ValueError("Invalid segment mapping or category eligibility")
        eligible = categories[categories.eligible.eq(1)].set_index("category_id")
        report.update(
            valid_user_ids=bool(sub.user_id.isin(segments.user_id).all()),
            valid_category_ids=bool(sub.category_id.isin(eligible.index).all()),
            valid_rates=bool(sub.rate_pct.isin(rules["rate_grid_pct"]).all()),
            valid_category_rate_limits=bool(
                sub.rate_pct.le(sub.category_id.map(eligible.r_max_pct)).all()
            ),
            no_duplicate_pairs=not sub.duplicated(PAIR).any(),
            max_three_categories=bool(
                sub.groupby("user_id").size().le(rules["max_categories_per_client_month"]).all()
            ),
        )
        joined = sub.merge(
            segments[["user_id", "segment_id"]], on="user_id", validate="many_to_one"
        )
        sizes = segments.groupby("segment_id").size()
        coverage = joined.groupby([*GROUP, "rate_pct"]).user_id.nunique().reset_index(name="actual")
        report["segment_consistency"] = bool(
            report["valid_user_ids"] and coverage.actual.eq(coverage.segment_id.map(sizes)).all()
        )
        # Verify ledger coverage before arithmetic: missing entries cannot be treated as free offers.
        ledger = organic_spend[organic_spend.category_id.isin(eligible.index)]
        if (
            len(ledger) != len(segments) * len(eligible)
            or not ledger.user_id.isin(segments.user_id).all()
            or not ledger.eligible.eq(1).all()
            or not np.isfinite(ledger[BASE].to_numpy(dtype=float)).all()
            or ledger[BASE].lt(0).any()
        ):
            raise ValueError("Incomplete or invalid eligible budget ledger")
        base = ledger.set_index(PAIR)[BASE].map(lambda x: Decimal(str(x)))
        horizon = int(rules["evaluation_horizon_months"])
        limit = (
            sum(base, Decimal(0)) * horizon * Decimal(str(rules["budget_share_of_organic_spend"]))
        )
        report["total_budget_rub"] = float(limit)
        if report["valid_user_ids"] and report["valid_category_ids"] and report["valid_rates"]:
            used = (
                sum(
                    (base.at[(u, c)] * r for u, c, r in sub.itertuples(index=False, name=None)),
                    Decimal(0),
                )
                * horizon
                / 100
            )
            report.update(nominal_cost_rub=float(used), budget_valid=used <= limit)
        report["errors"].extend(key for key in CHECKS if report[key] is not True)
    except (ValueError, KeyError, TypeError, OverflowError, OSError, csv.Error) as exc:
        report["errors"].append(str(exc))
    report["is_valid"] = not report["errors"]
    return report


def export_submission(
    path: Path,
    recommendations: pd.DataFrame,
    segments: pd.DataFrame,
    user_predictions: pd.DataFrame,
    organic_spend: pd.DataFrame,
    categories: pd.DataFrame,
    rules: dict,
    raw_data: Path,
    *,
    manifest: dict,
) -> dict:
    """Publish the checked CSV atomically; return diagnostics and preserve prior output on failure.

    A final export requires a real-run manifest and the official validator to pass.
    """
    if manifest.get("is_mock") is not False:
        raise ValueError("Final export requires a real-run manifest (is_mock=false)")
    selected = build_selected_offers(
        recommendations, segments, user_predictions, organic_spend, categories
    )
    submission = selected[CSV_COLUMNS]
    expected = build_submission(recommendations, segments)
    if not submission.equals(expected):
        raise ValueError("Selected offers disagree with expanded segment policy")
    raw_users = pd.read_csv(raw_data / "users.csv", sep=";", usecols=["user_id"])
    _unique(raw_users, ["user_id"])
    if set(raw_users.user_id) != set(segments.user_id):
        raise ValueError("Segment mapping does not cover the official user list")
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as temporary:
        staged = Path(temporary) / "submission.csv"
        submission.to_csv(staged, sep=";", index=False)
        report = validate_submission(staged, segments, categories, organic_spend, rules)
        matches_policy = _parse_submission(staged).equals(expected.astype("int64"))
        report.update(
            prediction_aggregation_consistency=True, selected_offers_consistency=matches_policy
        )
        if not matches_policy:
            report["is_valid"] = False
            report["errors"].append("Serialized CSV differs from the segment policy")
        if report["is_valid"]:
            run = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "hackathon_cashback/check_submission.py"),
                    str(staged),
                    "--data",
                    str(raw_data),
                ],
                capture_output=True,
                text=True,
            )
            report.update(
                official_validator_exit_code=run.returncode,
                official_validator_passed=run.returncode == 0,
                is_valid=run.returncode == 0,
            )
            if run.returncode:
                report["errors"].append((run.stdout + run.stderr).strip())
            else:
                staged.replace(path)
        return report
