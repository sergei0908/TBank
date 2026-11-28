"""What-if Simulator (P1, AGENTS §18.5): планируется после реального запуска BE."""

from __future__ import annotations

import streamlit as st
from components.filters import Filters
from data_loader import Snapshot


def render(snap: Snapshot, flt: Filters) -> None:
    st.header("What-if симулятор")
    st.info(
        "Приоритет P1. Будет пересчитывать стратегию через src/optimizer.py на candidates.parquet "
        "без переобучения ML. Результаты сценария не перезаписывают официальный submission.csv."
    )
