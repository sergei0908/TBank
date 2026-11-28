"""Customer Segments: размеры, банковские сегменты, cold start, профили ML1 (AGENTS §18.2)."""

from __future__ import annotations

import pandas as pd
import streamlit as st
from components import charts
from components.filters import Filters
from components.kpi import num, rub
from data_loader import Snapshot, segment_names


def render(snap: Snapshot, flt: Filters) -> None:
    st.header("Сегменты клиентов")
    st.caption("Сегменты построены ML1 по **историческому** поведению 2024 года.")
    segments = flt.apply(snap.table("segments"))
    if segments.empty:
        st.info("Нет клиентов для выбранных сегментов.")
        return

    names = segment_names(snap)
    sizes = segments.groupby("segment_id", as_index=False).agg(n_clients=("user_id", "nunique"))
    sizes = sizes.merge(names[["segment_id", "segment_name"]], on="segment_id", how="left")
    cold = int(segments["is_cold_start"].sum()) if "is_cold_start" in segments else 0
    cols = st.columns(3)
    cols[0].metric("Клиентов", num(segments["user_id"].nunique()))
    cols[1].metric("Сегментов", num(sizes["segment_id"].nunique()))
    cols[2].metric("Cold start (без истории)", num(cold))

    left, right = st.columns(2)
    left.plotly_chart(
        charts.bar(sizes, "segment_name", "n_clients", "Размер сегментов", "Клиентов"),
        width="stretch",
    )
    if "bank_segment" in segments:
        cross = pd.crosstab(segments["segment_name"], segments["bank_segment"])
        right.plotly_chart(
            charts.heatmap(cross, "Наши сегменты × банковский сегмент", "Клиентов"),
            width="stretch",
        )

    profiles = snap.extras.get("segment_profiles")
    cat_profiles = snap.extras.get("segment_category_profiles")
    if profiles is None and cat_profiles is None:
        st.info(
            "Профили сегментов (средние траты, чек, структура категорий) появятся после "
            "реального запуска ML1: artifacts/segment_profiles.parquet."
        )
        return
    if profiles is not None:
        st.subheader("Профили сегментов (2024)")
        view = flt.apply(profiles).copy()
        for col in ("avg_monthly_spend_rub", "avg_transaction_rub"):
            if col in view:
                view[col] = view[col].map(rub)
        st.dataframe(view, hide_index=True, width="stretch")
    if cat_profiles is not None and "category_share" in cat_profiles:
        st.subheader("Структура расходов: доля категории в тратах сегмента, %")
        data = flt.apply(cat_profiles)
        if not data.empty:
            label = "category_name" if "category_name" in data else "category_id"
            pivot = data.pivot_table(
                index="segment_id", columns=label, values="category_share", aggfunc="sum"
            )
            st.plotly_chart(
                charts.heatmap(pivot * 100, "Сегмент × категория", "% трат", fmt=".1f"),
                width="stretch",
            )
