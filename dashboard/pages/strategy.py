"""Cashback Strategy: выбранные категории и ставки по сегментам с объяснением (AGENTS §18.3)."""

from __future__ import annotations

import streamlit as st
from components import charts
from components.filters import Filters
from data_loader import Snapshot, segment_names

COLUMNS = {
    "segment_id": "Сегмент",
    "segment_name": "Название",
    "category_name": "Категория",
    "rate_pct": "Ставка, %",
    "n_clients": "Клиентов",
    "uplift_rub": "Uplift, ₽",
    "nominal_cost_rub": "Номинал, ₽",
    "expected_cashback_cost_rub": "Выплаты, ₽",
    "incremental_profit_rub": "Доп. прибыль, ₽",
    "roi_pct": "ROI, %",
    "is_supported": "Достаточно данных",
    "selection_reason": "Почему выбрано",
}


def render(snap: Snapshot, flt: Filters) -> None:
    st.header("Стратегия кешбэка")
    st.caption("Одинаковые условия для всех клиентов сегмента на весь квартал. Значения — прогноз.")
    recs = snap.table("recommendations")
    if recs.empty:
        st.info("В снимке нет recommendations.parquet.")
        return
    if "is_selected" in recs:
        recs = recs[recs["is_selected"].astype(bool)]
    recs = flt.apply(recs).merge(
        segment_names(snap)[["segment_id", "segment_name"]], on="segment_id", how="left"
    )
    if recs.empty:
        st.info("Для выбранных условий выгодные предложения не найдены.")
        return

    label = "category_name" if "category_name" in recs else "category_id"
    pivot = recs.pivot_table(index="segment_name", columns=label, values="rate_pct", aggfunc="max")
    st.plotly_chart(
        charts.heatmap(pivot, "Выбранные ставки: сегмент × категория", "Ставка, %", zmin=0),
        width="stretch",
    )
    st.plotly_chart(
        charts.bar(
            recs,
            "segment_name",
            "nominal_cost_rub",
            "Номинальная стоимость по сегментам",
            "₽ за квартал",
            color=label,
        ),
        width="stretch",
    )

    st.subheader("Выбранные предложения")
    cross = snap.extras.get("economics_crosscheck")
    columns = dict(COLUMNS)
    if cross is not None:
        hist = cross[
            [
                "segment_id",
                "category_id",
                "rate_pct",
                "model_profit_per_client_month_rub",
                "hist_profit_adjusted_rub",
                "hist_n_treated",
                "conflict",
            ]
        ]
        recs = recs.merge(hist, on=["segment_id", "category_id", "rate_pct"], how="left")
        recs["conflict"] = recs["conflict"].map({True: "⚠️ не подтверждается", False: "✅"})
        columns |= {
            "model_profit_per_client_month_rub": "Модель, ₽/клиент-мес",
            "hist_profit_adjusted_rub": "История 2025, ₽/клиент-мес",
            "hist_n_treated": "Назначений в истории",
            "conflict": "Сверка с историей",
        }
    table = recs[[c for c in columns if c in recs]].rename(columns=columns)
    st.dataframe(table.round(1), hide_index=True, width="stretch")
    if cross is not None:
        bad = cross[cross["conflict"]]
        if len(bad):
            share = bad["model_profit_rub"].sum() / cross["model_profit_rub"].sum()
            st.warning(
                f"{len(bad)} из {len(cross)} предложений ({share:.0%} прогнозной прибыли) "
                "убыточны по истории кампаний 2025 с поправкой на базу клиента. "
                "Подробно — «Проверки и качество».",
                icon="⚠️",
            )
    else:
        st.caption("Сверка с историей появится после notebooks/t8_economics_validation.py.")

    st.subheader("Файл сдачи")
    if snap.submission is None:
        st.info("В снимке нет файла сдачи.")
        return
    kind = "официальный" if snap.submission_name == "submission.csv" else "демонстрационный"
    st.caption(
        f"{snap.submission_name}: {len(snap.submission)} строк, {kind}. "
        "Скачивается целиком, фильтры к файлу не применяются."
    )
    st.download_button(
        f"Скачать {snap.submission_name}",
        snap.submission.to_csv(sep=";", index=False).encode("utf-8"),
        file_name=snap.submission_name,
        mime="text/csv",
    )
