"""Batch counterfactual forecasts and contract aggregation."""

import numpy as np
import pandas as pd

from .config import load_offer_rules
from .schemas import MONTH_KEY, UNCERTAINTY, USER_KEY
from .segmentation_handoff import allowed_rates
from .uplift import ACTION, CONTROL, SEGMENT, TREATED
from .validation import SPEND

MONEY = ["baseline_spend_rub", "predicted_spend_rub"]
COUNTS = [TREATED, CONTROL]
USER_COLUMNS = [*USER_KEY, *SPEND, *COUNTS, "is_supported", "fallback_level", "model_name", "as_of"]


def cast_predictions(rows):
    ints = {col: "int32" for col in ["user_id", "segment_id", "category_id", "n_clients", *COUNTS]}
    types = dict(
        ints,
        rate_pct="int16",
        is_supported="bool",
        month="string",
        fallback_level="string",
        model_name="string",
        as_of="string",
    )
    return rows.astype({col: dtype for col, dtype in types.items() if col in rows})


def iter_user_predictions(
    model, features, segments, categories, config, *, rules=None, batch_size=1024
):
    """Keep each customer in one batch, using the same historical inputs for every month."""
    if batch_size < 1:
        raise ValueError("batch_size must be positive")
    if features is not None and (
        features.user_id.duplicated().any() or set(features.user_id) != set(segments.user_id)
    ):
        raise ValueError("User feature roster differs from the segment roster")
    periods = config["periods"]
    rates = allowed_rates(
        categories.assign(eligible=categories.eligible.eq(1)),
        rules if rules is not None else load_offer_rules(config),
    )
    months = pd.period_range(periods["forecast_start"], periods["forecast_end"], freq="M").astype(
        str
    )
    if months[0] < periods["history_end_exclusive"][:7]:
        raise ValueError("Forecast horizon overlaps historical data")
    roster = segments[SEGMENT].sort_values("user_id").reset_index(drop=True)
    for start in range(0, len(roster), batch_size):
        customers = roster.iloc[start : start + batch_size]
        grid = customers.merge(pd.DataFrame({"month": months}), how="cross").merge(
            rates, how="cross"
        )
        rows = model.predict(model.baseline.history.enrich(grid))
        rows["as_of"] = periods["history_end_exclusive"]
        yield cast_predictions(rows[USER_COLUMNS])


def predict_user_spend(model, features, segments, categories, config):
    return pd.concat(
        iter_user_predictions(model, features, segments, categories, config), ignore_index=True
    )


def support_metadata(model):
    """Each activity layer is disjoint within its category, including pooled fallback."""
    positive = model.response.groupby(ACTION)[COUNTS].sum().reset_index()
    zero = model.control_counts.rename(CONTROL).reset_index().assign(rate_pct=0, **{TREATED: 0})
    return pd.concat([positive, zero], ignore_index=True)


def monthly_partial(user_predictions, segments):
    users = user_predictions.merge(
        segments[["user_id", "segment_id"]],
        on="user_id",
        validate="many_to_one",
    )
    if len(users) != len(user_predictions):
        raise ValueError("Unknown user in forecast")
    control = users.drop_duplicates(USER_KEY[:-1]).assign(
        rate_pct=0, predicted_spend_rub=lambda rows: rows.baseline_spend_rub
    )
    return (
        pd.concat([users, control], ignore_index=True)
        .groupby([*MONTH_KEY, "model_name"], observed=True)
        .agg(
            **{col: (col, "sum") for col in MONEY},
            n_clients=("user_id", "size"),
            is_supported=("is_supported", "all"),
        )
        .reset_index()
    )


def finish_aggregation(partials, metadata):
    monthly = (
        pd.concat(partials, ignore_index=True)
        .groupby([*MONTH_KEY, "model_name"], observed=True)
        .agg(
            **{col: (col, "sum") for col in [*MONEY, "n_clients"]},
            is_supported=("is_supported", "all"),
        )
        .reset_index()
        .merge(metadata, on=ACTION, how="left", validate="many_to_one")
    )
    monthly[COUNTS] = monthly[COUNTS].fillna(0)
    zero = monthly.rate_pct.eq(0)
    monthly["is_supported"] = monthly.is_supported.where(~zero, monthly[CONTROL].gt(0))
    quarter = (
        monthly.groupby([*ACTION, "model_name"], observed=True)
        .agg(
            **{col: (col, "sum") for col in MONEY},
            **{col: (col, "first") for col in ["n_clients", *COUNTS]},
            is_supported=("is_supported", "all"),
        )
        .reset_index()
    )
    for col in UNCERTAINTY:
        quarter[col] = np.where(quarter.rate_pct.eq(0), 0.0, np.nan)
    for table in (monthly, quarter):
        table["uplift_rub"] = table.predicted_spend_rub - table.baseline_spend_rub
        table["uplift_pct"] = (
            100 * table.uplift_rub / table.baseline_spend_rub.where(table.baseline_spend_rub.gt(0))
        )
    return cast_predictions(monthly), cast_predictions(quarter)


def aggregate_predictions(user_predictions, segments, support_metadata):
    return finish_aggregation([monthly_partial(user_predictions, segments)], support_metadata)


def predict_spend(model, features, segments, categories, config):
    batches = iter_user_predictions(model, features, segments, categories, config)
    return finish_aggregation(
        [monthly_partial(batch, segments) for batch in batches], support_metadata(model)
    )
