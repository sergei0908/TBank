"""What-if симулятор (AGENTS §18.5): ручная стратегия на кандидатах снимка без переобучения ML.

Пользователь выбирает для каждого сегмента до трёх пар «категория × ставка» и стресс-множитель
эффекта. Экономика пересчитывается из candidates.parquet по формулам CONTRACTS §9.3:
  прогноз трат = база + k × uplift; выплаты = ставка × прогноз трат;
  доход = m_c × k × uplift; прибыль = доход − выплаты; номинал — из снимка (база валидатора).
Сценарий не перезаписывает официальный submission.csv.
"""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from components.filters import Filters
from components.kpi import kpi_row, pct, rub
from data_loader import ARTIFACTS, Snapshot, segment_names

NONE = "—"
SLOTS = 3


def _exclusions() -> set[tuple[int, int, int]]:
    path = ARTIFACTS / "analytics" / "history_screen_exclusions.csv"
    if not path.exists():
        return set()
    ex = pd.read_csv(path, sep=";")
    return set(zip(ex["segment_id"], ex["category_id"], ex["rate_pct"], strict=True))


def _economics(rows: pd.DataFrame, k: float) -> pd.DataFrame:
    out = rows.copy()
    out["uplift_sim_rub"] = out["uplift_rub"] * k
    out["spend_sim_rub"] = out["baseline_spend_rub"] + out["uplift_sim_rub"]
    out["cashback_sim_rub"] = out["rate_pct"] / 100 * out["spend_sim_rub"]
    out["revenue_sim_rub"] = out["m_c"] * out["uplift_sim_rub"]
    out["profit_sim_rub"] = out["revenue_sim_rub"] - out["cashback_sim_rub"]
    return out


def _totals(rows: pd.DataFrame) -> dict:
    cashback = float(rows["cashback_sim_rub"].sum())
    profit = float(rows["profit_sim_rub"].sum())
    return {
        "nominal": float(rows["nominal_cost_rub"].sum()),
        "cashback": cashback,
        "profit": profit,
        "roi": profit / cashback * 100 if cashback else None,
        "clients": int(rows.drop_duplicates("segment_id")["n_clients"].sum()),
    }


def _key(seg: int, slot: int, part: str) -> str:
    return f"sim_{seg}_{slot}_{part}"


def _reset(defaults: dict[int, list[tuple[str, int]]], seg_ids: list[int]) -> None:
    for seg in seg_ids:
        chosen = defaults.get(seg, [])
        for slot in range(SLOTS):
            name, rate = chosen[slot] if slot < len(chosen) else (NONE, 1)
            st.session_state[_key(seg, slot, "cat")] = name
            st.session_state[_key(seg, slot, "rate")] = rate
    st.session_state["sim_k"] = 100


def render(snap: Snapshot, flt: Filters) -> None:
    st.header("What-if симулятор")
    st.caption(
        "Соберите свою стратегию из кандидатов снимка и сравните с решением оптимизатора. "
        "Значения — прогноз модели на Q4 2025. Официальный submission.csv не меняется."
    )
    cand = snap.table("candidates")
    if cand.empty:
        st.info("В снимке нет candidates.parquet.")
        return
    cand = cand[cand["eligible"].astype(bool)] if "eligible" in cand else cand
    budget = float(snap.budget.get("total_budget_rub", 0.0))
    seg = segment_names(snap)
    seg_ids = [int(s) for s in seg["segment_id"]]
    seg_label = dict(zip(seg["segment_id"], seg["segment_name"], strict=True))
    excluded = _exclusions()

    recs = snap.table("recommendations")
    recs = recs[recs["is_selected"].astype(bool)] if "is_selected" in recs else recs
    defaults: dict[int, list[tuple[str, int]]] = {}
    for r in recs.itertuples():
        defaults.setdefault(int(r.segment_id), []).append((r.category_name, int(r.rate_pct)))
    if "sim_k" not in st.session_state:
        _reset(defaults, seg_ids)

    left, right = st.columns([3, 1])
    left.slider(
        "Стресс-тест: доля прогнозного эффекта, %",
        min_value=0,
        max_value=150,
        step=10,
        key="sim_k",
        help="100% — эффект как в модели. 50% — кешбэк поднимает траты вдвое слабее прогноза.",
    )
    right.button(
        "Вернуть решение оптимизатора", on_click=_reset, args=(defaults, seg_ids), width="stretch"
    )
    k = st.session_state["sim_k"] / 100

    picked = []
    for seg_id in seg_ids:
        options = cand[cand["segment_id"] == seg_id]
        names = [NONE, *sorted(options["category_name"].unique())]
        with st.expander(f"Сегмент {seg_id} · {seg_label.get(seg_id, '')}", expanded=False):
            cols = st.columns(SLOTS)
            for slot, col in enumerate(cols):
                name = col.selectbox(f"Категория {slot + 1}", names, key=_key(seg_id, slot, "cat"))
                rates = sorted(options.loc[options["category_name"] == name, "rate_pct"].unique())
                if name == NONE or not rates:
                    continue
                if st.session_state.get(_key(seg_id, slot, "rate")) not in rates:
                    st.session_state[_key(seg_id, slot, "rate")] = int(rates[0])
                rate = col.selectbox(
                    "Ставка, %",
                    [int(x) for x in rates],
                    key=_key(seg_id, slot, "rate"),
                )
                row = options[(options["category_name"] == name) & (options["rate_pct"] == rate)]
                picked.append(row.iloc[0])

    scenario = pd.DataFrame(picked)
    optimizer = _economics(
        cand.merge(
            recs[["segment_id", "category_id", "rate_pct"]],
            on=["segment_id", "category_id", "rate_pct"],
        ),
        k,
    )
    opt = _totals(optimizer)

    errors = []
    if not scenario.empty:
        dup = scenario.duplicated(["segment_id", "category_id"])
        if dup.any():
            errors.append("В одном сегменте категория выбрана дважды — уберите повтор.")
        scenario = _economics(scenario.drop_duplicates(["segment_id", "category_id"]), k)
        sim = _totals(scenario)
    else:
        sim = {"nominal": 0.0, "cashback": 0.0, "profit": 0.0, "roi": None, "clients": 0}
    if sim["nominal"] > budget:
        errors.append(f"Номинал {rub(sim['nominal'])} превышает бюджет {rub(budget)}.")
    for e in errors:
        st.error(e)

    st.subheader("Сценарий против оптимизатора")
    kpi_row(
        [
            ("Номинал", rub(sim["nominal"]), f"Бюджет {rub(budget)}"),
            ("Бюджет использован", pct(sim["nominal"] / budget * 100 if budget else None), None),
            ("Ожидаемые выплаты", rub(sim["cashback"]), "Ставка × прогноз трат"),
            (
                "Доп. прибыль",
                rub(sim["profit"]),
                f"Оптимизатор: {rub(opt['profit'])}",
            ),
            ("ROI", pct(sim["roi"]), f"Оптимизатор: {pct(opt['roi'])}"),
        ]
    )
    gain = float(((optimizer["m_c"] - optimizer["rate_pct"] / 100) * optimizer["uplift_rub"]).sum())
    fixed = float((optimizer["rate_pct"] / 100 * optimizer["baseline_spend_rub"]).sum())
    if gain > 0:
        st.caption(
            f"Решение оптимизатора безубыточно, пока реальный эффект кешбэка не ниже "
            f"{fixed / gain:.0%} от прогноза модели."
        )
    delta = sim["profit"] - opt["profit"]
    if abs(delta) < 1:
        st.success("Сценарий совпадает с решением оптимизатора по прибыли.")
    elif delta < 0:
        st.warning(f"Сценарий хуже оптимизатора на {rub(-delta)} прогнозной прибыли.")
    else:
        st.info(
            f"Сценарий лучше оптимизатора на {rub(delta)} — проверьте предупреждения: "
            "оптимизатор не выбирает неподдержанные историей сценарии."
        )

    if scenario.empty:
        st.info("Выберите хотя бы одну категорию в сегментах выше.")
        return

    flags = []
    for r in scenario.itertuples():
        notes = []
        if not bool(r.is_supported):
            notes.append("нет исторической поддержки")
        if (r.segment_id, r.category_id, r.rate_pct) in excluded:
            notes.append("конфликт с историей 2025 (T12)")
        if r.profit_sim_rub <= 0:
            notes.append("убыточно по прогнозу")
        flags.append("⚠️ " + "; ".join(notes) if notes else "✅")
    scenario["flag"] = flags
    if (scenario["flag"] != "✅").any():
        st.warning(
            "В сценарии есть предложения, которые оптимизатор бы не выбрал — см. столбец «Риск»."
        )

    fig = go.Figure(
        go.Bar(
            x=[f"С{r.segment_id} · {r.category_name} {r.rate_pct}%" for r in scenario.itertuples()],
            y=scenario["profit_sim_rub"],
            marker_color=["#FFDD2D" if v > 0 else "#E5484D" for v in scenario["profit_sim_rub"]],
            text=[rub(v) for v in scenario["profit_sim_rub"]],
            textposition="outside",
        )
    )
    fig.update_layout(
        title="Прогнозная прибыль по предложениям сценария",
        height=360,
        margin=dict(l=10, r=10, t=50, b=10),
        yaxis_title="₽ за квартал",
        plot_bgcolor="rgba(0,0,0,0)",
    )
    st.plotly_chart(fig, width="stretch")

    table = scenario[
        [
            "segment_id",
            "category_name",
            "rate_pct",
            "n_clients",
            "nominal_cost_rub",
            "cashback_sim_rub",
            "uplift_sim_rub",
            "profit_sim_rub",
            "flag",
        ]
    ].rename(
        columns={
            "segment_id": "Сегмент",
            "category_name": "Категория",
            "rate_pct": "Ставка, %",
            "n_clients": "Клиентов",
            "nominal_cost_rub": "Номинал, ₽",
            "cashback_sim_rub": "Выплаты, ₽",
            "uplift_sim_rub": "Прирост трат, ₽",
            "profit_sim_rub": "Доп. прибыль, ₽",
            "flag": "Риск",
        }
    )
    st.dataframe(table.round(0), hide_index=True, width="stretch")
    st.caption(
        "Формулы как в решении BE: выплаты = ставка × (база + эффект), доход = маржа × эффект, "
        "прибыль = доход − выплаты; номинал — база валидатора × ставка × 3. "
        "Стресс-множитель меняет только эффект модели."
    )
