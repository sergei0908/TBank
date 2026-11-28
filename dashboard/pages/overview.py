"""Overview: глобальные KPI кампании и KPI выбранной области (AGENTS §18.1)."""

from __future__ import annotations

import streamlit as st
from components import charts
from components.filters import Filters
from components.kpi import aggregate_offers, kpi_row, num, pct, rub
from data_loader import Snapshot, categories, segment_names


def render(snap: Snapshot, flt: Filters) -> None:
    st.header("Обзор кампании Q4 2025")
    st.caption(
        "Все денежные показатели, кроме бюджета, — **прогноз модели** на октябрь–декабрь 2025."
    )
    b = snap.budget
    if not b:
        st.warning("В снимке нет budget_summary.json.")
        return

    st.subheader("Вся кампания")
    kpi_row(
        [
            ("Официальный бюджет", rub(b.get("total_budget_rub")), "0,25% × 3 × база 2024"),
            (
                "Использовано",
                rub(b.get("nominal_cost_rub")),
                f"{pct(b.get('budget_utilization_pct'))} бюджета, номинальная стоимость",
            ),
            ("Остаток", rub(b.get("remaining_budget_rub")), None),
            (
                "Охват клиентов",
                pct(b.get("coverage_pct")),
                f"{num(b.get('n_clients_covered'))} из {num(b.get('n_clients_total'))}",
            ),
        ]
    )
    kpi_row(
        [
            ("Доп. оборот (прогноз)", rub(b.get("incremental_spend_rub")), None),
            ("Ожидаемые выплаты", rub(b.get("expected_cashback_cost_rub")), "Не равно номиналу"),
            ("Доп. прибыль (прогноз)", rub(b.get("incremental_profit_rub")), None),
            ("ROI", pct(b.get("roi_pct")), "Доп. прибыль / ожидаемые выплаты"),
        ]
    )

    offers = snap.table("selected_offers")
    segments = snap.table("segments")
    population = segments
    if flt.segment_ids and not segments.empty:
        population = segments[segments["segment_id"].isin(flt.segment_ids)]
    if flt.is_active:
        st.subheader("Выбранная область")
        st.caption("Официальный бюджет не меняется при фильтрации; охват — уникальные клиенты.")
        a = aggregate_offers(flt.apply(offers), len(population))
        kpi_row(
            [
                ("Номинальная стоимость", rub(a["nominal_cost_rub"]), None),
                ("Ожидаемые выплаты", rub(a["expected_cashback_cost_rub"]), None),
                ("Доп. прибыль", rub(a["incremental_profit_rub"]), None),
                ("Охват", pct(a["coverage_pct"]), f"{num(a['n_clients'])} клиентов"),
            ]
        )

    st.subheader("Распределение номинального бюджета")
    shown = flt.apply(offers)
    if shown.empty:
        st.info("Для выбранных условий выгодные предложения не найдены.")
        return
    seg = segment_names(snap)
    cat = categories(snap)
    by_seg = shown.groupby("segment_id", as_index=False)["nominal_cost_rub"].sum()
    by_seg = by_seg.merge(seg[["segment_id", "segment_name"]], on="segment_id", how="left")
    by_cat = shown.groupby("category_id", as_index=False)["nominal_cost_rub"].sum()
    by_cat = by_cat.merge(cat[["category_id", "category_name"]], on="category_id", how="left")
    left, right = st.columns(2)
    left.plotly_chart(
        charts.bar(by_seg, "segment_name", "nominal_cost_rub", "По сегментам", "₽ за квартал"),
        width="stretch",
    )
    right.plotly_chart(
        charts.bar(by_cat, "category_name", "nominal_cost_rub", "По категориям", "₽ за квартал"),
        width="stretch",
    )
