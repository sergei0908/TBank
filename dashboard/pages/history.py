"""История (факт): реальные сегменты ML1 и эффект кешбэка 2025 (AGENTS §17.2–17.3, §18.2)."""

from __future__ import annotations

import pandas as pd
import streamlit as st
from components import charts
from components.filters import Filters
from components.kpi import num, pct, rub

FACT = "**Исторические данные** (факт), не прогноз на Q4."


def _missing(command: str) -> None:
    st.info(f"Данных нет. Запустите: `{command}`")


def render_segments(hist: dict, flt: Filters) -> None:
    st.header("Сегменты клиентов — 2024")
    st.caption(f"{FACT} Сегментация ML1 по поведению 2024 года.")
    profiles = hist.get("segment_profiles")
    if profiles is None:
        _missing("python -m src.segmentation")
        return
    profiles = flt.apply(profiles)
    metrics = hist.get("segmentation_metrics", {})
    cols = st.columns(4)
    cols[0].metric("Клиентов", num(profiles["n_clients"].sum()))
    cols[1].metric("Сегментов", num(len(profiles)))
    cols[2].metric("Без истории", num(profiles["n_cold_start_clients"].sum()))
    cols[3].metric(
        "Метод", str(metrics.get("selected_method", "—")), help="Silhouette, ARI — в метриках"
    )

    view = profiles[
        [
            "segment_id",
            "segment_name",
            "n_clients",
            "avg_monthly_spend_rub",
            "avg_transaction_rub",
            "avg_monthly_transactions",
            "avg_online_share",
            "segment_description",
        ]
    ].rename(
        columns={
            "segment_id": "ID",
            "segment_name": "Сегмент",
            "n_clients": "Клиентов",
            "avg_monthly_spend_rub": "Траты, ₽/мес",
            "avg_transaction_rub": "Средний чек, ₽",
            "avg_monthly_transactions": "Покупок в мес",
            "avg_online_share": "Доля онлайн",
            "segment_description": "Описание",
        }
    )
    st.dataframe(
        view.style.format(
            {
                "Траты, ₽/мес": "{:,.0f}",
                "Средний чек, ₽": "{:,.0f}",
                "Покупок в мес": "{:.0f}",
                "Доля онлайн": "{:.0%}",
            }
        ),
        hide_index=True,
        width="stretch",
    )
    left, right = st.columns(2)
    left.plotly_chart(
        charts.bar(profiles, "segment_name", "n_clients", "Размер сегментов", "Клиентов"),
        width="stretch",
    )
    right.plotly_chart(
        charts.bar(profiles, "segment_name", "avg_monthly_spend_rub", "Средние траты", "₽ в месяц"),
        width="stretch",
    )

    seg = hist.get("segments")
    if seg is not None and "bank_segment" in seg:
        seg = flt.apply(seg)
        cross = pd.crosstab(seg["segment_id"], seg["bank_segment"])
        st.plotly_chart(
            charts.heatmap(cross, "Наши сегменты × банковский сегмент", "Клиентов"),
            width="stretch",
        )
    cat = hist.get("segment_category_profiles")
    if cat is not None:
        data = flt.apply(cat)
        data = data[data["segment_id"] != 0] if not flt.segment_ids else data
        pivot = data.pivot_table(
            index="segment_id", columns="category_name", values="category_share", aggfunc="sum"
        )
        st.plotly_chart(
            charts.heatmap(pivot * 100, "Доля категории в тратах сегмента, %", "%", fmt=".1f"),
            width="stretch",
        )


def render_campaigns(hist: dict, flt: Filters) -> None:
    st.header("Эффект кешбэка — кампании 2025")
    st.caption(
        f"{FACT} Сравнение клиентов с назначением и без в том же месяце, категории и слое "
        "активности 2024. Прибыль = маржа × прирост − фактический кешбэк."
    )
    rate = hist.get("effect_rate")
    if rate is None:
        _missing("python notebooks/t5_campaign_analysis.py")
        return

    by_cat = hist.get("effect_category_rate")
    if flt.category_ids and by_cat is not None:
        rate = (
            flt.apply(by_cat)
            .groupby("rate_pct", as_index=False)
            .apply(
                lambda g: pd.Series(
                    {
                        c: (g[c] * g["n_treated"]).sum() / g["n_treated"].sum()
                        for c in (
                            "uplift_pct",
                            "incremental_revenue_rub",
                            "cashback_rub",
                            "profit_rub",
                        )
                    }
                    | {"n_treated": g["n_treated"].sum()}
                ),
                include_groups=False,
            )
        )
    if flt.rate_pcts:
        rate = rate[rate["rate_pct"].isin(flt.rate_pcts)]
    if rate.empty:
        st.info("Для выбранных условий данных нет.")
        return

    best = rate.loc[rate["profit_rub"].idxmax()]
    cols = st.columns(3)
    cols[0].metric("Назначений", num(rate["n_treated"].sum()))
    cols[1].metric("Прирост трат при 1%", pct(rate.loc[rate["rate_pct"] == 1, "uplift_pct"].max()))
    cols[2].metric(
        "Лучшая ставка по прибыли",
        f"{int(best['rate_pct'])}%",
        help=f"{rub(best['profit_rub'], 1)} на клиента-месяц",
    )
    rate = rate.assign(rate=rate["rate_pct"].astype(int).astype(str) + "%")
    left, right = st.columns(2)
    left.plotly_chart(
        charts.bar(rate, "rate", "uplift_pct", "Прирост трат к контролю", "%"), width="stretch"
    )
    econ = rate.melt(
        id_vars="rate",
        value_vars=["incremental_revenue_rub", "cashback_rub", "profit_rub"],
        var_name="Показатель",
        value_name="rub",
    ).replace(
        {
            "incremental_revenue_rub": "Доход банка",
            "cashback_rub": "Кешбэк",
            "profit_rub": "Прибыль",
        }
    )
    right.plotly_chart(
        charts.bar(
            econ,
            "rate",
            "rub",
            "Экономика на клиента-месяц",
            "₽",
            color="Показатель",
            barmode="group",
        ),
        width="stretch",
    )

    if by_cat is not None:
        data = flt.apply(by_cat)
        if not data.empty:
            names = (
                hist["segment_category_profiles"][["category_id", "category_name"]]
                .drop_duplicates()
                .set_index("category_id")["category_name"]
                if "segment_category_profiles" in hist
                else pd.Series(dtype=str)
            )
            data = data.assign(category=data["category_id"].map(names).fillna(data["category_id"]))
            pivot = data.pivot_table(index="category", columns="rate_pct", values="profit_rub")
            pivot.columns = [f"{c}%" for c in pivot.columns]
            st.plotly_chart(
                charts.diverging_heatmap(
                    pivot, "Прибыль банка, ₽ на клиента-месяц: категория × ставка"
                ),
                width="stretch",
            )
            st.caption("Ни одна положительная оценка не значима на уровне 95% (см. отчёт T5).")

    by_seg = hist.get("effect_segment_rate")
    if by_seg is not None:
        data = flt.apply(by_seg)
        if not data.empty:
            st.plotly_chart(
                charts.line(
                    data.assign(segment=data["segment_id"].astype(str)),
                    "rate_pct",
                    "profit_rub",
                    "segment",
                    "Прибыль по сегментам ML1",
                    "₽ на клиента-месяц",
                ),
                width="stretch",
            )
