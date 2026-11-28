"""Графики Plotly в едином стиле: жёлтый акцент, нейтральный фон (AGENTS §18.7)."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

ACCENT = "#FFDD2D"
NEUTRAL = "#9AA0A6"
DARK = "#333333"
NEGATIVE = "#E5484D"
SEQUENCE = [ACCENT, "#5B8DEF", "#43B581", "#F2994A", "#9B51E0", NEUTRAL]


def _layout(fig: go.Figure, title: str, height: int = 360) -> go.Figure:
    fig.update_layout(
        title=title,
        height=height,
        margin={"l": 10, "r": 10, "t": 50, "b": 10},
        plot_bgcolor="white",
        legend={"orientation": "h", "y": -0.2},
        font={"size": 13},
    )
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="#EEEEEE")
    return fig


def bar(
    frame: pd.DataFrame, x: str, y: str, title: str, y_title: str, color=None, barmode="relative"
) -> go.Figure:
    fig = px.bar(
        frame,
        x=x,
        y=y,
        color=color,
        barmode=barmode,
        color_discrete_sequence=SEQUENCE if color else [ACCENT],
        text_auto=".3s",
    )
    fig.update_traces(marker_line_color=DARK, marker_line_width=1)
    fig.update_yaxes(title=y_title)
    fig.update_xaxes(title=None, type="category")
    fig.update_layout(legend_title_text="")
    return _layout(fig, title)


def heatmap(
    pivot: pd.DataFrame, title: str, value_title: str, fmt: str = ".0f", zmin: float | None = None
) -> go.Figure:
    fig = px.imshow(
        pivot,
        text_auto=fmt,
        aspect="auto",
        color_continuous_scale=["#FFFFFF", ACCENT, "#B8860B"],
        labels={"color": value_title},
        range_color=None if zmin is None else (zmin, float(pivot.max().max())),
    )
    fig.update_xaxes(title=None, side="bottom")
    fig.update_yaxes(title=None)
    return _layout(fig, title, height=max(300, 60 * len(pivot) + 120))


def rate_response(frame: pd.DataFrame, title: str) -> go.Figure:
    """rate → прогноз расходов / uplift / выплаты / прибыль; неподдержанные ставки отмечены."""
    fig = go.Figure()
    series = [
        ("predicted_spend_rub", "Прогноз расходов", NEUTRAL),
        ("uplift_rub", "Uplift", "#5B8DEF"),
        ("expected_cashback_cost_rub", "Ожидаемые выплаты", "#F2994A"),
        ("incremental_profit_rub", "Доп. прибыль", "#43B581"),
    ]
    for column, name, color in series:
        if column in frame:
            fig.add_trace(
                go.Scatter(
                    x=frame["rate_pct"],
                    y=frame[column],
                    name=name,
                    mode="lines+markers",
                    line={"color": color, "width": 2},
                )
            )
    if "is_supported" in frame:
        weak = frame[~frame["is_supported"].astype(bool)]
        if not weak.empty and "uplift_rub" in weak:
            fig.add_trace(
                go.Scatter(
                    x=weak["rate_pct"],
                    y=weak["uplift_rub"],
                    name="Мало наблюдений",
                    mode="markers",
                    marker={"symbol": "x", "size": 12, "color": NEGATIVE},
                )
            )
    fig.add_hline(y=0, line_color=DARK, line_width=1)
    fig.update_xaxes(title="Ставка, %", type="category")
    fig.update_yaxes(title="₽ за квартал")
    return _layout(fig, title, height=420)


def line(frame: pd.DataFrame, x: str, y: str, color: str, title: str, y_title: str) -> go.Figure:
    fig = px.line(frame, x=x, y=y, color=color, markers=True, color_discrete_sequence=SEQUENCE)
    fig.update_yaxes(title=y_title)
    fig.update_xaxes(title=None, type="category")
    return _layout(fig, title)


def diverging_heatmap(pivot: pd.DataFrame, title: str) -> go.Figure:
    """Красный — убыток, зелёный — прибыль; 0 по центру."""
    lim = float(pivot.abs().stack().quantile(0.95)) if not pivot.empty else 1.0
    fig = px.imshow(
        pivot,
        text_auto=".0f",
        aspect="auto",
        color_continuous_scale="RdYlGn",
        zmin=-lim,
        zmax=lim,
        labels={"color": "₽"},
    )
    fig.update_xaxes(title=None, side="bottom")
    fig.update_yaxes(title=None)
    return _layout(fig, title, height=max(320, 28 * len(pivot) + 140))
