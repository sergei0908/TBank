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


REVIEW_CHECKS = {
    "temporal_split_verified": "Временная валидация: обучение только на прошлом",
    "metrics_reproduced_from_backtest": "Метрики пересчитаны из backtest и совпали",
    "calibration_better_than_naive": "Калибровка uplift лучше Seasonal Naive",
    "popularity_policy_worse_than_no_cashback": "Popularity Policy хуже «ничего не предлагать»",
}

MODEL_NAMES = {
    "seasonal_naive": "Seasonal Naive",
    "statistical_uplift": "Statistical Uplift",
    "catboost_s_learner": "CatBoost S-Learner",
    "popularity_policy": "Popularity Policy",
    "no_cashback": "Ничего не предлагать",
}


def _render_model(metrics: dict) -> None:
    selected = metrics.get("selected_model", "")
    st.markdown(
        f"Выбрана **{MODEL_NAMES.get(selected, selected)}**. Обучение "
        f"{metrics.get('train_start')}…{metrics.get('train_end')}, валидация "
        f"{metrics.get('validation_start')}, тест {metrics.get('test_start')}…"
        f"{metrics.get('test_end')}."
    )
    holdout = metrics.get("holdout", {})
    rows = []
    for key, m in holdout.get("models", {}).items():
        rows.append(
            {
                "Модель": MODEL_NAMES.get(key, key) + (" ✓" if key == selected else ""),
                "MAE, ₽": round(m["mae_rub"]),
                "RMSE, ₽": round(m["rmse_rub"]),
                "WAPE, %": round(m["wape_pct"], 1),
                "Смещение, ₽": round(m["bias_rub"]),
                "Ошибка калибровки uplift, ₽": round(m["uplift_calibration_error_rub"]),
            }
        )
    if rows:
        st.caption("Точность на тесте (август–сентябрь 2025), клиент × категория × месяц")
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    policies = holdout.get("policies", {})
    rows = []
    for key in ("statistical_uplift", "popularity_policy", "no_cashback"):
        if key not in policies:
            continue
        p = policies[key]
        ci = policies.get("vs_no_cashback", {}).get(key, {}).get("paired_95_ci_rub", [0, 0])
        rows.append(
            {
                "Политика": MODEL_NAMES[key],
                "Предложений": p["offer_count"],
                "Номинал, ₽": round(p["nominal_cost_rub"]),
                "Прибыль, ₽": round(p["profit_rub"]),
                "95% ДИ, ₽": f"{ci[0]:,.0f} … {ci[1]:,.0f}".replace(",", " "),
            }
        )
    if rows:
        st.caption("Экономика политик на тесте (август–сентябрь 2025), факт по истории")
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    if metrics.get("selection_reason"):
        st.caption(f"Причина выбора (ML2): {metrics['selection_reason']}")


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

    st.subheader("Модель ML2")
    metrics = snap.extras.get("model_metrics")
    if metrics:
        _render_model(metrics)
    else:
        st.info("Метрики модели не оценены: model_metrics.json от ML2 отсутствует.")

    review = snap.extras.get("model_review")
    if review:
        st.subheader("Независимая проверка модели (T9)")
        rows = [
            {"Проверка": label, "Результат": _status(review.get(key))}
            for key, label in REVIEW_CHECKS.items()
        ]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        for warning in review.get("warnings", []):
            st.warning(warning, icon="⚠️")

    gate = snap.extras.get("strategy_gate")
    if gate is not None:
        st.subheader("Предложения по истории 2025 (T12)")
        st.caption(
            "Та же стратегия на фактических эффектах кампаний 2025: слои «активен / неактивен "
            "в категории» взвешены их долями в сегменте."
        )
        view = gate[
            [
                "segment_id",
                "category_name",
                "rate_pct",
                "n_clients",
                "active_share",
                "model_profit_rub",
                "hist_profit_rub",
                "hist_profit_low_rub",
                "hist_profit_high_rub",
                "verdict",
            ]
        ].rename(
            columns={
                "segment_id": "Сегмент",
                "category_name": "Категория",
                "rate_pct": "Ставка, %",
                "n_clients": "Клиентов",
                "active_share": "Активны в категории",
                "model_profit_rub": "Прогноз, ₽",
                "hist_profit_rub": "История, ₽",
                "hist_profit_low_rub": "ДИ от, ₽",
                "hist_profit_high_rub": "ДИ до, ₽",
                "verdict": "Вердикт",
            }
        )
        st.dataframe(view.round(2), hide_index=True, width="stretch")
    periods = snap.extras.get("strategy_gate_periods")
    if periods is not None:
        st.caption(
            "Вся стратегия по периодам истории, ₽ за квартал. Модель обучалась на январе–июле; "
            "август–сентябрь — независимая проверка."
        )
        labels = {
            "2025": "Весь 2025 (янв–сен)",
            "train": "Янв–июл: обучение модели",
            "holdout": "Авг–сен: независимая проверка",
        }
        view = pd.DataFrame(
            {
                "Период": periods["period"].map(labels),
                "Прогноз, ₽": periods["model_profit_rub"].round(0),
                "История, ₽": periods["hist_profit_rub"].round(0),
                "ДИ от, ₽": periods["hist_profit_low_rub"].round(0),
                "ДИ до, ₽": periods["hist_profit_high_rub"].round(0),
                "Вероятность прибыли": (periods["prob_positive"] * 100)
                .round(0)
                .astype(int)
                .astype(str)
                + "%",
                "Проблемные предложения": periods["bad_offers"].replace("", "—"),
            }
        )
        st.dataframe(view, hide_index=True, width="stretch")

    walk = snap.extras.get("walk_forward")
    if walk:
        st.subheader("Walk-forward: решение по янв–июл, проверка на авг–сен (T13)")
        st.caption(
            "Политики A–C построены без знания августа–сентября; D — финальный снимок "
            "(обучен на всей истории, справочно). Прибыль — ₽ за квартал по кампаниям авг–сен."
        )
        view = pd.DataFrame(walk["policies"])
        view = pd.DataFrame(
            {
                "Политика": view["name"],
                "Предложений": view["n_offers"],
                "Номинал, ₽": view["nominal_cost_rub"].round(0),
                "Факт авг–сен, ₽": view["test_profit_rub"].round(0),
                "ДИ от, ₽": view["test_low_rub"].round(0),
                "ДИ до, ₽": view["test_high_rub"].round(0),
                "Вероятность прибыли": (view["prob_positive"] * 100)
                .round(0)
                .astype(int)
                .astype(str)
                + "%",
            }
        )
        st.dataframe(view, hide_index=True, width="stretch")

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
