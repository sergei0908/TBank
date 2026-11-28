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
        charts.heatmap(pivot, "Выбранные ставки: сегмент × категория", "Ставка, %"),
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
    table = recs[[c for c in COLUMNS if c in recs]].rename(columns=COLUMNS)
    st.dataframe(table, hide_index=True, width="stretch")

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
