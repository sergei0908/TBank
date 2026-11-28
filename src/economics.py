"""Quarterly candidate economics for the segment-quarter policy."""

from typing import Any

import numpy as np
import pandas as pd

from .config import load_offer_rules

BASE = "organic_monthly_spend_validator_rub"
KEY = ["segment_id", "category_id", "rate_pct"]


def _check_key(table: pd.DataFrame, key: list[str], name: str) -> None:
    if table[key].isna().any().any() or table.duplicated(key).any():
        raise ValueError(f"{name}: missing or duplicate key {key}")


def eligible_budget_base(
    ledger: pd.DataFrame, segments: pd.DataFrame, categories: pd.DataFrame
) -> pd.Series:
    """Validate the client/category ledger and return the catalog-eligible bases."""
    pair = ["user_id", "category_id"]
    _check_key(categories, ["category_id"], "categories")
    _check_key(segments, ["user_id"], "segments")
    flags = categories.set_index("category_id").eligible
    if not flags.isin([0, 1]).all():
        raise ValueError("Invalid category eligibility")
    expected = ledger.category_id.map(flags)
    valid = (
        ledger.user_id.isin(segments.user_id)
        & expected.notna()
        & ledger.eligible.isin([0, 1])
        & ledger.eligible.eq(expected)
        & ~ledger.duplicated(pair)
        & np.isfinite(ledger[BASE])
        & ledger[BASE].ge(0)
    ).fillna(False)
    if not valid.all():
        raise ValueError(f"Invalid budget ledger row: {ledger.loc[~valid].iloc[0].to_dict()}")
    eligible = ledger.loc[expected.eq(1)]
    allowed = flags.index[flags.eq(1)]
    if len(eligible) != len(segments) * len(allowed):
        grid = pd.MultiIndex.from_product([segments.user_id, allowed], names=pair)
        missing = grid.difference(pd.MultiIndex.from_frame(eligible[pair]))
        raise ValueError(f"Missing budget ledger pair: {missing[0]}")
    return eligible[BASE]


def build_candidates(
    predictions: pd.DataFrame,
    organic_spend: pd.DataFrame,
    segments: pd.DataFrame,
    categories: pd.DataFrame,
    config: dict[str, Any],
) -> pd.DataFrame:
    """Price legal positive rates using quarterly segment forecasts and the 2024 ledger.

    Keep unsupported and unprofitable options with exclusion reasons. Unknown IDs,
    duplicate keys and incomplete segment costs are input errors. Inputs are read-only.
    """
    options = config["optimization"]
    if (
        options["objective_mode"] != "profit"
        or options["risk_beta"]
        or options["lambda_client_value"]
    ):
        raise ValueError("Only the base profit objective with disabled risk penalty is implemented")
    rules = load_offer_rules(config)
    _check_key(predictions, KEY, "predictions")
    _check_key(segments, ["user_id"], "segments")
    _check_key(categories, ["category_id"], "categories")
    _check_key(organic_spend, ["user_id", "category_id"], "organic_spend")
    if segments.segment_id.isna().any():
        raise ValueError("Missing segment assignment")
    if not organic_spend.user_id.isin(segments.user_id).all():
        raise ValueError("Unknown user in organic_spend")
    if not predictions.category_id.isin(categories.category_id).all():
        raise ValueError("Unknown category in predictions")
    members = segments.groupby("segment_id").size()
    if not predictions.n_clients.eq(predictions.segment_id.map(members)).fillna(False).all():
        raise ValueError("Prediction segment size disagrees with segments")

    catalog = categories[["category_id", "name", "m_c", "eligible", "r_max_pct"]].rename(
        columns={"name": "category_name"}
    )
    if not catalog.eligible.isin([0, 1]).all():
        raise ValueError("Invalid category eligibility")
    rows = predictions.merge(catalog, on="category_id", validate="many_to_one")
    rows = rows.loc[
        rows.eligible.eq(1)
        & rows.rate_pct.gt(0)
        & rows.rate_pct.isin(rules["rate_grid_pct"])
        & rows.rate_pct.le(rows.r_max_pct)
    ].copy()
    rows["eligible"] = rows.eligible.astype(bool)
    rows["r_max_pct"] = rows.r_max_pct.astype("int16")
    financials = rows[["m_c", "predicted_spend_rub", "baseline_spend_rub", "uplift_rub"]]
    if (
        not np.isfinite(financials.to_numpy(dtype=float)).all()
        or (rows[["predicted_spend_rub", "baseline_spend_rub"]] < 0).any().any()
    ):
        raise ValueError("Invalid quarterly forecast or margin")
    if not np.allclose(rows.uplift_rub, rows.predicted_spend_rub - rows.baseline_spend_rub):
        raise ValueError("Quarterly uplift does not reconcile to forecast")
    if not rows.is_supported.isin([True, False]).all():
        raise ValueError("Missing or invalid support flag")

    ledger = organic_spend.merge(
        segments[["user_id", "segment_id"]], on="user_id", validate="many_to_one"
    )
    if not np.isfinite(ledger[BASE].to_numpy(dtype=float)).all() or ledger[BASE].lt(0).any():
        raise ValueError("Invalid nominal budget base")
    totals = ledger.groupby(["segment_id", "category_id"])[BASE].agg(["sum", "count"])
    costs = rows.join(totals, on=["segment_id", "category_id"])
    if not costs["count"].eq(costs.n_clients).all():
        raise ValueError("Incomplete budget ledger for a segment and category")
    rate = rows.rate_pct.astype(float) / 100
    rows["nominal_cost_rub"] = costs["sum"] * rate * rules["evaluation_horizon_months"]
    payout = rows["expected_cashback_cost_rub"] = rate * rows.predicted_spend_rub
    margin = rows["incremental_revenue_rub"] = rows.m_c * rows.uplift_rub
    profit = rows["incremental_profit_rub"] = margin - payout
    rows["roi_pct"] = profit.div(payout.where(payout.gt(0))).mul(100)
    rows["client_value_rub"] = payout
    rows["risk_penalty_rub"] = 0.0
    rows["score_rub"] = profit
    reasons = pd.Series(None, index=rows.index, dtype="string")
    reasons.loc[profit.le(0)] = "non_positive_profit"
    if options["exclude_unsupported_candidates"]:
        reasons.loc[rows.is_supported.eq(False)] = "unsupported"
    rows["is_candidate"] = reasons.isna()
    rows["exclusion_reason"] = reasons
    return rows.reset_index(drop=True)
