"""Batch counterfactual forecasts and contract aggregation."""

import numpy as np
import pandas as pd

from .config import load_offer_rules
from .schemas import MONTH_KEY, UNCERTAINTY, USER_KEY
from .segmentation_handoff import BASELINE_ONLY, allowed_rates
from .uplift import ACTION, CONTROL, SEGMENT, TREATED
from .validation import SPEND

MONEY = ["baseline_spend_rub", "predicted_spend_rub"]
COUNTS = [TREATED, CONTROL]
# The segment may contain at most a quarter of users outside the active historical layer.
MAX_INACTIVE_SHARE = 0.25
HEAVY_TAIL_CATEGORY_ID = 22
HEAVY_TAIL_REASON = "heavy_tail_screen"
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
    eligibility = activity_support(model, roster, rates).set_index(ACTION)["active_layer_eligible"]
    for start in range(0, len(roster), batch_size):
        customers = roster.iloc[start : start + batch_size]
        grid = customers.merge(pd.DataFrame({"month": months}), how="cross").merge(
            rates, how="cross"
        )
        rows = model.predict(model.baseline.history.enrich(grid)).join(
            eligibility, on=ACTION, validate="many_to_one"
        )
        fallback = ~rows.activity_2024 & ~rows.is_supported & rows.active_layer_eligible.eq(True)
        rows.loc[fallback, "predicted_spend_rub"] = rows.loc[fallback, "baseline_spend_rub"]
        rows.loc[fallback, "uplift_rub"] = 0.0
        rows.loc[fallback, "is_supported"] = True
        rows.loc[fallback, "fallback_level"] = BASELINE_ONLY
        rows["as_of"] = periods["history_end_exclusive"]
        yield cast_predictions(rows[USER_COLUMNS])


def predict_user_spend(model, features, segments, categories, config):
    return pd.concat(
        iter_user_predictions(model, features, segments, categories, config), ignore_index=True
    )


def activity_support(model, segments, rates):
    """Measure the inactive share against the complete roster, before splitting batches."""
    by_category = ACTION[:2]
    annual = model.baseline.history.annual
    active_members = (
        annual[annual.gt(0)]
        .reset_index()
        .merge(segments[["user_id", "segment_id"]], on="user_id", validate="many_to_one")
    )
    sizes = segments.groupby("segment_id").size()
    active_counts = active_members.groupby(by_category).size().rename("n_active")
    categories = rates.category_id.unique()
    cohort = pd.MultiIndex.from_product([sizes.index, categories], names=by_category)
    inactivity = (
        1 - active_counts.reindex(cohort, fill_value=0) / sizes.reindex(cohort, level="segment_id")
    ).rename("share_inactive_clients")
    active = model.response.loc[model.response.activity_2024.eq(True), [*ACTION, "is_supported"]]
    return (
        inactivity.reset_index()
        .merge(rates, on="category_id", validate="many_to_many")
        .merge(active, on=ACTION, how="left", validate="one_to_one")
        .assign(
            active_layer_eligible=lambda rows: (
                rows.is_supported.eq(True) & rows.share_inactive_clients.le(MAX_INACTIVE_SHARE)
            )
        )
        .drop(columns="is_supported")
    )


def support_metadata(model, segments, rates):
    """Keep historical counts and segment eligibility independent of inference batching."""
    positive = model.response.groupby(ACTION)[COUNTS].sum().reset_index()
    positive = activity_support(model, segments, rates).merge(
        positive, on=ACTION, how="left", validate="one_to_one"
    )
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
    users["without_layer_support"] = (
        ~users.is_supported | users.fallback_level.eq(BASELINE_ONLY)
    ).astype("int32")
    control = users.drop_duplicates(USER_KEY[:-1]).assign(
        rate_pct=0,
        predicted_spend_rub=lambda rows: rows.baseline_spend_rub,
        without_layer_support=0,
    )
    return (
        pd.concat([users, control], ignore_index=True)
        .groupby([*MONTH_KEY, "model_name"], observed=True)
        .agg(
            **{col: (col, "sum") for col in MONEY},
            n_clients=("user_id", "size"),
            without_layer_support=("without_layer_support", "sum"),
            is_supported=("is_supported", "all"),
        )
        .reset_index()
    )


def finish_aggregation(partials, metadata):
    monthly = (
        pd.concat(partials, ignore_index=True)
        .groupby([*MONTH_KEY, "model_name"], observed=True)
        .agg(
            **{col: (col, "sum") for col in [*MONEY, "n_clients", "without_layer_support"]},
            is_supported=("is_supported", "all"),
        )
        .reset_index()
        .merge(metadata, on=ACTION, how="left", validate="many_to_one")
    )
    monthly[COUNTS] = monthly[COUNTS].fillna(0)
    zero = monthly.rate_pct.eq(0)
    screened = monthly.category_id.eq(HEAVY_TAIL_CATEGORY_ID) & ~zero
    monthly["meets_activity_rule"] = monthly.active_layer_eligible.eq(True) & monthly.is_supported
    monthly["is_supported"] = (monthly.meets_activity_rule & ~screened).where(
        ~zero, monthly[CONTROL].gt(0)
    )
    quarter = (
        monthly.groupby([*ACTION, "model_name"], observed=True)
        .agg(
            **{col: (col, "sum") for col in MONEY},
            **{col: (col, "first") for col in ["n_clients", *COUNTS, "share_inactive_clients"]},
            without_layer_support=("without_layer_support", "max"),
            meets_activity_rule=("meets_activity_rule", "all"),
            is_supported=("is_supported", "all"),
        )
        .reset_index()
    )
    positive = quarter.loc[quarter.rate_pct.gt(0)].copy()
    diagnostics = positive[[*ACTION, "n_clients", "meets_activity_rule", "is_supported"]].assign(
        share_inactive_clients=positive.share_inactive_clients,
        share_unsupported_clients=positive.without_layer_support / positive.n_clients,
        exclusion_reason=pd.Series(pd.NA, index=positive.index, dtype="string"),
    )
    diagnostics.loc[~diagnostics.meets_activity_rule, "exclusion_reason"] = "unsupported"
    diagnostics.loc[diagnostics.category_id.eq(HEAVY_TAIL_CATEGORY_ID), "exclusion_reason"] = (
        HEAVY_TAIL_REASON
    )
    for col in UNCERTAINTY:
        quarter[col] = np.where(quarter.rate_pct.eq(0), 0.0, np.nan)
    for table in (monthly, quarter):
        table["uplift_rub"] = table.predicted_spend_rub - table.baseline_spend_rub
        table["uplift_pct"] = (
            100 * table.uplift_rub / table.baseline_spend_rub.where(table.baseline_spend_rub.gt(0))
        )
        table.drop(
            columns=[
                "without_layer_support",
                "meets_activity_rule",
                "share_inactive_clients",
            ],
            inplace=True,
        )
    monthly = monthly.drop(columns="active_layer_eligible")
    return cast_predictions(monthly), cast_predictions(quarter), cast_predictions(diagnostics)


def aggregate_predictions(user_predictions, segments, support_metadata):
    monthly, quarter, _ = finish_aggregation(
        [monthly_partial(user_predictions, segments)], support_metadata
    )
    return monthly, quarter


def predict_spend(model, features, segments, categories, config):
    batches = iter_user_predictions(model, features, segments, categories, config)
    partials = [monthly_partial(batch, segments) for batch in batches]
    rates = partials[0].loc[lambda rows: rows.rate_pct.gt(0), ACTION[1:]].drop_duplicates()
    monthly, quarter, _ = finish_aggregation(partials, support_metadata(model, segments, rates))
    return monthly, quarter
