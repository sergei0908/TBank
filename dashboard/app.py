"""Cashback Intelligence — дашборд. Запуск из корня: streamlit run dashboard/app.py

Источник: один снимок BE (CONTRACTS §13). По умолчанию — последний реальный запуск
(artifacts/manifest.json), иначе демонстрационный (artifacts/mock/decision).
Явный путь: переменная окружения DASHBOARD_SNAPSHOT или поле в боковой панели.
"""

from __future__ import annotations

from pathlib import Path

import streamlit as st
from components.filters import sidebar_filters
from data_loader import (
    Snapshot,
    categories,
    history_version,
    load_history,
    load_snapshot,
    resolve_snapshot_dir,
    segment_names,
    snapshot_version,
)
from pages import (
    history,
    model_quality,
    overview,
    rate_response,
    segments,
    simulator,
    strategy,
)

st.set_page_config(page_title="Cashback Intelligence", page_icon="💳", layout="wide")


@st.cache_data(show_spinner="Загружаю артефакты…")
def _load(path: str, version: float) -> Snapshot:
    return load_snapshot(Path(path))


@st.cache_data(show_spinner="Загружаю историю…")
def _history(version: float) -> dict:
    return load_history()


def _snapshot() -> Snapshot | None:
    st.sidebar.title("Cashback Intelligence")
    custom = st.sidebar.text_input("Каталог снимка (необязательно)", "")
    path = resolve_snapshot_dir(custom or None)
    if path is None:
        st.error(
            "Снимок не найден. Реальный запуск: make decision; демо: python -m src.pipeline --mock."
        )
        return None
    return _load(str(path), snapshot_version(path))


snap = _snapshot()
if snap is not None:

    def demo_banner() -> None:
        if snap.is_mock:
            st.warning("DEMO DATA — демонстрационные данные", icon="⚠️")

    st.sidebar.caption(
        f"run_id: `{snap.run_id}`  \nмодель: `{snap.manifest.get('selected_model', '—')}`  \n"
        f"прогноз: {snap.manifest.get('forecast_start')}…{snap.manifest.get('forecast_end')}"
    )
    cand = snap.table("candidates")
    rates = sorted(cand["rate_pct"].unique().tolist()) if "rate_pct" in cand else []
    months_df = snap.table("monthly_predictions")
    months = sorted(months_df["month"].unique().tolist()) if "month" in months_df else []
    flt = sidebar_filters(segment_names(snap), categories(snap), rates, months)

    def page_overview() -> None:
        demo_banner()
        overview.render(snap, flt)

    def page_segments() -> None:
        demo_banner()
        segments.render(snap, flt)

    def page_strategy() -> None:
        demo_banner()
        strategy.render(snap, flt)

    def page_rate_response() -> None:
        demo_banner()
        rate_response.render(snap, flt)

    def page_quality() -> None:
        demo_banner()
        model_quality.render(snap, flt)

    def page_simulator() -> None:
        demo_banner()
        simulator.render(snap, flt)

    hist = _history(history_version())

    def page_history_segments() -> None:
        history.render_segments(hist, flt)

    def page_history_campaigns() -> None:
        history.render_campaigns(hist, flt)

    st.navigation(
        {
            "Решение Q4 2025 (прогноз)": [
                st.Page(page_overview, title="Обзор", icon="📊", default=True),
                st.Page(page_strategy, title="Стратегия", icon="🎯"),
                st.Page(page_rate_response, title="Реакция на ставку", icon="📈"),
                st.Page(page_segments, title="Сегменты в решении", icon="👥"),
                st.Page(page_quality, title="Проверки и качество", icon="✅"),
                st.Page(page_simulator, title="What-if", icon="🧪"),
            ],
            "История 2024–2025 (факт)": [
                st.Page(page_history_segments, title="Сегменты 2024", icon="🗂️"),
                st.Page(page_history_campaigns, title="Эффект кешбэка", icon="💡"),
            ],
        }
    ).run()
