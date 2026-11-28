"""Acceptance checks for the ML prediction handoff (CONTRACTS.md sections 7–8)."""

import numpy as np
import pandas as pd
from pandas.api.types import is_bool_dtype, is_float_dtype, is_integer_dtype

from .validation import SPEND

COUNTS = ["n_treated_observations", "n_control_observations"]
USER_KEY = ["user_id", "month", "category_id", "rate_pct"]
MONTH_KEY = ["segment_id", "month", "category_id", "rate_pct"]
QUARTER_KEY = ["segment_id", "category_id", "rate_pct"]
UNCERTAINTY = ["uplift_std_error_rub", "uplift_ci_lower_rub", "uplift_ci_upper_rub"]


def _schema(table, keys, extra):
    required = set(keys + SPEND + COUNTS + ["is_supported", "model_name"] + extra)
    missing = required.difference(table.columns)
    if missing:
        raise ValueError(f"Missing columns: {sorted(missing)}")
    nullable = set(UNCERTAINTY + ["uplift_pct"])
    if table[list(required - nullable)].isna().any().any() or table.duplicated(keys).any():
        raise ValueError(f"Missing values or duplicate prediction key {keys}")
    for col in required:
        if col in ["segment_id", "user_id", "category_id", "n_clients", *COUNTS, "rate_pct"]:
            width = 2 if col == "rate_pct" else 4
            if not is_integer_dtype(table[col]) or table[col].dtype.itemsize != width:
                raise ValueError(f"Invalid integer type: {col}")
        if col in SPEND + UNCERTAINTY + ["uplift_pct"]:
            values = table[col].dropna()
            if (
                not is_float_dtype(table[col])
                or table[col].dtype.itemsize != 8
                or not np.isfinite(values).all()
            ):
                raise ValueError(f"Invalid float column: {col}")
    if not is_bool_dtype(table.is_supported) or (table[COUNTS] < 0).any().any():
        raise ValueError("Invalid historical support")
    if (table[SPEND[:2]] < 0).any().any() or not np.allclose(
        table.uplift_rub, table.predicted_spend_rub - table.baseline_spend_rub, rtol=1e-9, atol=1e-8
    ):
        raise ValueError("Invalid predicted spend or uplift")


def _compare(expected, actual, label):
    expected, actual = expected.sort_index(), actual.sort_index()
    if not expected.index.equals(actual.index) or not np.allclose(
        expected.to_numpy(), actual.to_numpy(), rtol=1e-9, atol=1e-8
    ):
        raise ValueError(f"Inconsistent {label} aggregation or keys")


def validate_predictions(
    users: pd.DataFrame,
    monthly: pd.DataFrame,
    quarter: pd.DataFrame,
    segments: pd.DataFrame,
    categories: pd.DataFrame,
    rules: dict,
    cutoff: str,
    model: str,
) -> None:
    """Validate all legal client scenarios and their segment/month/quarter aggregates."""
    _schema(users, USER_KEY, ["as_of", "fallback_level"])
    _schema(monthly, MONTH_KEY, ["n_clients", "uplift_pct"])
    _schema(quarter, QUARTER_KEY, ["n_clients", "uplift_pct", *UNCERTAINTY])
    if (
        segments.user_id.duplicated().any()
        or segments[["user_id", "segment_id"]].isna().any().any()
    ):
        raise ValueError("Invalid client-to-segment mapping")
    if (
        not all(t.model_name.eq(model).all() for t in (users, monthly, quarter))
        or not users.as_of.eq(cutoff).all()
    ):
        raise ValueError("Mixed model or forecast cutoff")
    months = pd.period_range(*rules["months"]["evaluation"], freq="M").astype(str)
    caps = categories[categories.eligible.eq(1)].set_index("category_id").r_max_pct
    rates = rules["rate_grid_pct"]
    combinations = sum(int(caps.ge(rate).sum()) for rate in rates)
    if (
        len(users) != len(segments) * len(months) * combinations
        or not users.user_id.isin(segments.user_id).all()
        or not users.month.isin(months).all()
        or not users.rate_pct.isin(rates).all()
        or not users.rate_pct.le(users.category_id.map(caps)).all()
    ):
        raise ValueError("Incomplete or illegal client prediction grid")
    base_key = USER_KEY[:-1]
    if users.groupby(base_key).baseline_spend_rub.nunique().ne(1).any():
        raise ValueError("Client baseline varies across rates")
    detail = users.merge(segments[["user_id", "segment_id"]], on="user_id", validate="many_to_one")
    sums = detail.groupby(MONTH_KEY)[SPEND].sum()
    _compare(sums, monthly[monthly.rate_pct.gt(0)].set_index(MONTH_KEY)[SPEND], "monthly")
    baseline = detail.drop_duplicates(base_key).groupby(MONTH_KEY[:-1]).baseline_spend_rub.sum()
    expected = baseline.to_frame().assign(predicted_spend_rub=baseline, uplift_rub=0.0)
    _compare(expected, monthly[monthly.rate_pct.eq(0)].set_index(MONTH_KEY[:-1])[SPEND], "control")
    if monthly.rate_pct.lt(0).any():
        raise ValueError("Negative segment rate")
    _compare(
        monthly.groupby(QUARTER_KEY)[SPEND].sum(),
        quarter.set_index(QUARTER_KEY)[SPEND],
        "quarterly",
    )
    sizes = segments.groupby("segment_id").size()
    for frame in (monthly, quarter):
        if not frame.n_clients.eq(frame.segment_id.map(sizes)).all():
            raise ValueError("Wrong segment population")
        pct = frame.uplift_rub.div(
            frame.baseline_spend_rub.where(frame.baseline_spend_rub.gt(0))
        ).mul(100)
        if not np.allclose(
            frame.uplift_pct.to_numpy(dtype=float), pct.to_numpy(dtype=float), equal_nan=True
        ):
            raise ValueError("Invalid relative uplift")
    support = detail.groupby(MONTH_KEY).is_supported.all()
    if (monthly.loc[monthly.rate_pct.gt(0)].set_index(MONTH_KEY).is_supported & ~support).any():
        raise ValueError("Monthly estimate hides unsupported clients")
    support = monthly.groupby(QUARTER_KEY).is_supported.all()
    if (quarter.set_index(QUARTER_KEY).is_supported & ~support).any():
        raise ValueError("Quarterly estimate hides unsupported months")
