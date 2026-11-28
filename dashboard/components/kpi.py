"""Форматирование чисел и KPI-карточки."""

from __future__ import annotations

import math

import pandas as pd
import streamlit as st

MONEY_COLUMNS = [
    "nominal_cost_rub",
    "expected_cashback_cost_rub",
    "uplift_rub",
    "incremental_revenue_rub",
    "incremental_profit_rub",
]


def rub(value: float | None, digits: int = 0) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "—"
    return f"{value:,.{digits}f} ₽".replace(",", " ")


def pct(value: float | None, digits: int = 1) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "—"
    return f"{value:.{digits}f}%"


def num(value: float | None) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "—"
    return f"{value:,.0f}".replace(",", " ")


def aggregate_offers(offers: pd.DataFrame, n_population: int) -> dict:
    """KPI по клиентским назначениям; ROI — из сумм, а не среднее по строкам (§11.1)."""
    if offers.empty:
        return {
            "nominal_cost_rub": 0.0,
            "expected_cashback_cost_rub": 0.0,
            "uplift_rub": 0.0,
            "incremental_revenue_rub": 0.0,
            "incremental_profit_rub": 0.0,
            "roi_pct": None,
            "n_clients": 0,
            "coverage_pct": 0.0 if n_population else None,
            "n_rows": 0,
        }
    sums = {c: float(offers[c].sum()) for c in MONEY_COLUMNS if c in offers}
    cashback = sums.get("expected_cashback_cost_rub", 0.0)
    profit = sums.get("incremental_profit_rub", 0.0)
    n_clients = int(offers["user_id"].nunique())
    return {
        **sums,
        "roi_pct": profit / cashback * 100 if cashback else None,
        "n_clients": n_clients,
        "coverage_pct": n_clients / n_population * 100 if n_population else None,
        "n_rows": len(offers),
    }


def kpi_row(items: list[tuple[str, str, str | None]]) -> None:
    """items: (подпись, значение, подсказка)."""
    cols = st.columns(len(items))
    for col, (label, value, help_text) in zip(cols, items, strict=True):
        col.metric(label, value, help=help_text)
