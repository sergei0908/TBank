"""Seasonal organic spend forecasts based on 2024 and campaign controls."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

PAIR = ["user_id", "category_id"]
TARGET = "spend_rub"
BASELINE = "baseline_spend_rub"
BASELINE_VARIANTS = ("same_month", "annual_mean", "control_trend")


@dataclass
class OrganicHistory:
    annual: pd.Series
    seasonal: pd.Series
    frequency: pd.Series
    category_prior: pd.Series

    def enrich(self, rows: pd.DataFrame) -> pd.DataFrame:
        result = rows.assign(calendar_month=rows.month.str[-2:])
        result = result.join(self.annual, on=PAIR)
        result = result.join(self.seasonal, on=[*PAIR, "calendar_month"])
        result = result.join(self.frequency, on="user_id")
        result["x"] = result.x.fillna(0.0)
        result["seasonal"] = result.seasonal.fillna(result.x)
        result["frequency"] = result.frequency.fillna(0.0)
        result["activity_2024"] = result.x.gt(0)
        return result


def organic_history(panel: pd.DataFrame, start: str, end: str) -> OrganicHistory:
    history = panel.loc[panel.month.between(start, end), [*PAIR, "month", TARGET, "n_transactions"]]
    organic = history.assign(calendar_month=history.month.str[-2:])
    annual = organic.groupby(PAIR)[TARGET].mean().rename("x")
    active_users = annual.groupby(level="user_id").sum().loc[lambda values: values.gt(0)].index
    category_prior = (
        annual.loc[annual.index.get_level_values("user_id").isin(active_users)]
        .groupby(level="category_id")
        .mean()
    )
    return OrganicHistory(
        annual,
        organic.set_index([*PAIR, "calendar_month"])[TARGET].rename("seasonal"),
        organic.groupby("user_id").n_transactions.sum().rename("frequency"),
        category_prior,
    )


@dataclass
class SeasonalNaive:
    history: OrganicHistory
    trends: pd.Series
    cold_controls: pd.Series
    method: str

    def predict(self, rows: pd.DataFrame) -> np.ndarray:
        if self.method == "same_month":
            prediction = rows.seasonal
        elif self.method == "annual_mean":
            prediction = rows.x
        else:
            trend = rows.category_id.map(self.trends).fillna(1.0)
            prediction = (rows.seasonal + rows.x) * 0.5 * trend
        prior = rows.category_id.map(self.cold_controls).fillna(
            rows.category_id.map(self.history.category_prior)
        )
        return prediction.where(~rows.is_cold_start, prior.fillna(0.0)).to_numpy(dtype=float)


def fit_baseline(train: pd.DataFrame, history: OrganicHistory, method: str) -> SeasonalNaive:
    if method not in BASELINE_VARIANTS:
        raise ValueError(f"Unknown seasonal baseline {method}")
    controls = train.loc[train.rate_pct.eq(0)]
    active = controls.loc[controls.activity_2024].assign(
        reference=lambda rows: (rows.x + rows.seasonal) * 0.5
    )
    totals = active.groupby("category_id")[[TARGET, "reference"]].sum()
    trend = totals[TARGET].div(totals.reference.where(totals.reference.gt(0))).clip(0.5, 2.0)
    cold = controls.loc[controls.is_cold_start].groupby("category_id")[TARGET].agg(["size", "mean"])
    return SeasonalNaive(history, trend, cold["mean"].where(cold["size"].ge(20)), method)
