"""Rate-response: как ставка влияет на прогноз, uplift, выплаты и прибыль (AGENTS §18.4)."""

from __future__ import annotations

import streamlit as st
from components import charts
from components.filters import Filters
from data_loader import Snapshot, categories, segment_names


def render(snap: Snapshot, flt: Filters) -> None:
    st.header("Реакция на ставку")
    st.caption("Прогноз модели на квартал. Крестик — ставка с недостаточной поддержкой в истории.")
    cand = snap.table("candidates")
    if cand.empty:
        st.info("В снимке нет candidates.parquet.")
        return
    seg = segment_names(snap)
    cat = categories(snap)
    seg_ids = flt.segment_ids or seg["segment_id"].tolist()
    cat_ids = flt.category_ids or cat["category_id"].tolist()
    seg_label = dict(zip(seg["segment_id"], seg["segment_name"], strict=True))
    cat_label = dict(zip(cat["category_id"], cat["category_name"], strict=True))
    # По умолчанию — первое выбранное предложение стратегии.
    recs = snap.table("recommendations")
    if not recs.empty and "is_selected" in recs:
        recs = recs[recs["is_selected"].astype(bool)]
    seg_default = recs["segment_id"].iloc[0] if not recs.empty else None
    cat_default = recs["category_id"].iloc[0] if not recs.empty else None
    seg_index = seg_ids.index(seg_default) if seg_default in seg_ids else 0
    cat_index = cat_ids.index(cat_default) if cat_default in cat_ids else 0
    left, right = st.columns(2)
    segment_id = left.selectbox(
        "Сегмент", seg_ids, index=seg_index, format_func=lambda s: str(seg_label.get(s, s))
    )
    category_id = right.selectbox(
        "Категория", cat_ids, index=cat_index, format_func=lambda c: str(cat_label.get(c, c))
    )

    curve = cand[(cand["segment_id"] == segment_id) & (cand["category_id"] == category_id)]
    curve = curve.sort_values("rate_pct")
    if curve.empty:
        st.info("Для выбранных условий выгодные предложения не найдены.")
        return
    title = f"{seg_label.get(segment_id, segment_id)} · {cat_label.get(category_id, category_id)}"
    st.plotly_chart(charts.rate_response(curve, title), width="stretch")
    cols = [
        "rate_pct",
        "baseline_spend_rub",
        "predicted_spend_rub",
        "uplift_rub",
        "nominal_cost_rub",
        "expected_cashback_cost_rub",
        "incremental_profit_rub",
        "is_supported",
        "is_candidate",
        "exclusion_reason",
    ]
    names = {
        "rate_pct": "Ставка, %",
        "baseline_spend_rub": "База, ₽",
        "predicted_spend_rub": "Прогноз трат, ₽",
        "uplift_rub": "Uplift, ₽",
        "nominal_cost_rub": "Номинал, ₽",
        "expected_cashback_cost_rub": "Выплаты, ₽",
        "incremental_profit_rub": "Доп. прибыль, ₽",
        "is_supported": "Поддержка в истории",
        "is_candidate": "Кандидат",
        "exclusion_reason": "Причина исключения",
    }
    table = curve[[c for c in cols if c in curve]].round(0).rename(columns=names)
    st.dataframe(table, hide_index=True, width="stretch")

    monthly = snap.table("monthly_predictions")
    if monthly.empty:
        return
    m = monthly[(monthly["segment_id"] == segment_id) & (monthly["category_id"] == category_id)]
    if flt.months:
        m = m[m["month"].isin(flt.months)]
    if not m.empty:
        st.plotly_chart(
            charts.line(
                m.assign(rate=m["rate_pct"].astype(str) + "%"),
                "month",
                "predicted_spend_rub",
                "rate",
                "Помесячный прогноз расходов по ставкам",
                "₽ в месяц",
            ),
            width="stretch",
        )
