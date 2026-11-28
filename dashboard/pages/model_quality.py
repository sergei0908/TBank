"""Проверки и качество: валидация снимка, метрики ML, независимая проверка аналитика (§18.6)."""

from __future__ import annotations

import pandas as pd
import streamlit as st
from components.filters import Filters
from data_loader import Snapshot

CHECKS = {
    "valid_user_ids": "Клиенты из анкеты",
    "valid_category_ids": "Категории доступны",
    "valid_rates": "Ставки из сетки",
    "valid_category_rate_limits": "Ставки не выше лимита категории",
    "no_duplicate_pairs": "Нет дублей клиент × категория",
    "max_three_categories": "Не более 3 категорий",
    "segment_consistency": "Одинаковые условия внутри сегмента",
    "budget_valid": "Бюджет не превышен",
    "official_validator_passed": "Официальный check_submission.py",
    "prediction_aggregation_consistency": "Прогнозы согласованы по уровням",
    "selected_offers_consistency": "Назначения согласованы с рекомендациями",
    "dashboard_consistency": "Дашборд согласован с CSV",
}


ECON_CHECKS = {
    "budget_matches": "Бюджет совпадает с независимым расчётом",
    "nominal_cost_verified": "Номинальная стоимость и лимит бюджета",
    "expected_cashback_verified": "Ожидаемые выплаты (≠ номиналу)",
    "incremental_profit_verified": "Доп. доход и прибыль",
    "segment_consistency_verified": "Одинаковые условия в сегментах",
    "baseline_comparison_verified": "Лучше наивной политики и «ничего не предлагать»",
}


def _status(value) -> str:
    return {True: "✅ да", False: "❌ нет"}.get(value, "— не проверено")


def render(snap: Snapshot, flt: Filters) -> None:
    st.header("Проверки и качество")
    v = snap.validation
    if v:
        overall = "✅ снимок валиден" if v.get("is_valid") else "❌ снимок не прошёл проверку"
        st.subheader(overall)
        rows = [{"Проверка": label, "Результат": _status(v.get(k))} for k, label in CHECKS.items()]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        for key in ("errors", "warnings"):
            if v.get(key):
                st.warning(f"{key}: " + "; ".join(map(str, v[key])))
    else:
        st.info("В снимке нет validation_report.json.")

    st.subheader("Модель")
    metrics = snap.extras.get("model_metrics")
    if metrics:
        st.json(metrics)
    else:
        st.info("Метрики модели не оценены: model_metrics.json от ML2 отсутствует.")
    backtest = snap.extras.get("backtest_results")
    if backtest is not None:
        st.dataframe(backtest, hide_index=True, width="stretch")

    st.subheader("Независимая проверка аналитика (T8)")
    econ = snap.extras.get("economics_validation")
    if econ:
        rows = [
            {"Проверка": label, "Результат": _status(econ.get(key))}
            for key, label in ECON_CHECKS.items()
        ]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        st.caption(
            f"Бюджет: аналитик {econ.get('independent_budget_rub'):,.2f} ₽, "
            f"снимок {econ.get('pipeline_budget_rub'):,.2f} ₽".replace(",", " ")
        )
        for warning in econ.get("warnings", []):
            st.warning(warning, icon="⚠️")
    else:
        st.info(
            "Нет проверки для этого run_id. Запустите: "
            "python notebooks/t8_economics_validation.py --snapshot <путь к снимку>"
        )

    with st.expander("Manifest запуска"):
        st.json(snap.manifest)
