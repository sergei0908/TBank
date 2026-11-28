"""Глобальные фильтры: segment_id и category_id обязательны, rate_pct и month — доп. (§13.2)."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd
import streamlit as st


@dataclass
class Filters:
    segment_ids: list[int]
    category_ids: list[int]
    rate_pcts: list[int]
    months: list[str]

    def apply(self, frame: pd.DataFrame) -> pd.DataFrame:
        """Фильтрует по колонкам, которые есть в таблице; пустой выбор = все."""
        if frame.empty:
            return frame
        mask = pd.Series(True, index=frame.index)
        for column, values in (
            ("segment_id", self.segment_ids),
            ("category_id", self.category_ids),
            ("rate_pct", self.rate_pcts),
            ("month", self.months),
        ):
            if values and column in frame:
                mask &= frame[column].isin(values)
        return frame[mask]

    @property
    def is_active(self) -> bool:
        return bool(self.segment_ids or self.category_ids or self.rate_pcts or self.months)


def sidebar_filters(
    segments: pd.DataFrame, categories: pd.DataFrame, rates: list[int], months: list[str]
) -> Filters:
    st.sidebar.markdown("### Фильтры")
    seg_labels = {
        int(r.segment_id): f"{int(r.segment_id)} · {r.segment_name}" for r in segments.itertuples()
    }
    cat_labels = {
        int(r.category_id): f"{int(r.category_id)} · {r.category_name}"
        for r in categories.itertuples()
    }
    segment_ids = st.sidebar.multiselect(
        "Сегмент", list(seg_labels), format_func=seg_labels.get, placeholder="Все сегменты"
    )
    category_ids = st.sidebar.multiselect(
        "Категория", list(cat_labels), format_func=cat_labels.get, placeholder="Все категории"
    )
    with st.sidebar.expander("Дополнительно"):
        rate_pcts = st.multiselect("Ставка, %", rates, placeholder="Все ставки")
        month_sel = st.multiselect("Месяц прогноза", months, placeholder="Весь квартал")
    st.sidebar.caption(
        "Фильтр месяца влияет только на помесячные прогнозы: политика назначается на весь квартал."
    )
    return Filters(segment_ids, category_ids, rate_pcts, month_sel)
