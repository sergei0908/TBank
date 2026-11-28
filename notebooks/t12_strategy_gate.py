"""T12. Ворота качества для стратегий: сравнение снимков BE по истории кампаний 2025.

Для каждого выбранного предложения (сегмент × категория × ставка) считает прибыль по истории
отдельно для слоёв «активен в категории в 2024» и «неактивен», взвешивает их долями этих слоёв
в сегменте и сравнивает с прогнозом модели. Даёт вердикт по каждому предложению и по снимку.

Метод слоя (как в T5/T8): получатели ставки vs контроль без назначения в том же месяце,
категории и слое активности; эффект = (траты − собственная база 2024) − то же у контроля;
прибыль = m_c × эффект − фактический кешбэк.

Интервалы — пуассоновский бутстрэп по клиентам (общие веса для всех предложений снимка),
поэтому учитывают повторы клиента по месяцам и связь предложений между собой.
Периоды: весь 2025 (основной), январь–июль (на нём обучалась модель) и август–сентябрь
(независимая проверка, как holdout ML2).

Запуск из корня репозитория:
    python notebooks/t12_strategy_gate.py --snapshot <путь1> [--snapshot <путь2> ...]
Выход: artifacts/analytics/strategy_gate.md, strategy_gate.json, strategy_gate.parquet,
strategy_gate_periods.parquet, history_screen_exclusions.csv, charts/strategy_gate.png
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

MIN_SEGMENT_ROWS = 30  # меньше — берём оценку по категории и ставке во всех сегментах
MIN_LAYER_ROWS = 10  # меньше — слой не оценён
N_BOOT = 500
SEED = 42
PERIODS = {
    "2025": ("2025-01", "2025-09", "Весь 2025 (янв–сен)"),
    "train": ("2025-01", "2025-07", "Янв–июл: обучение модели"),
    "holdout": ("2025-08", "2025-09", "Авг–сен: независимая проверка"),
}
MAIN_PERIOD = "2025"
PANEL_COLS = [
    "user_id",
    "month",
    "category_id",
    "spend_rub",
    "cashback_rub",
    "rate_pct",
    "is_treated",
    "eligible",
    "is_training_eligible",
    "organic_monthly_spend_rub",
]
BAD = ("убыточно по истории", "конфликт с моделью")


def fmt(x: float, d: int = 0) -> str:
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "—"
    return f"{x:,.{d}f}".replace(",", " ")


def load_history(processed: Path, cats: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    p = pd.read_parquet(processed / "panel.parquet", columns=PANEL_COLS)
    activity = (
        p.groupby(["user_id", "category_id"])["organic_monthly_spend_rub"]
        .first()
        .gt(0)
        .rename("active")
        .reset_index()
    )
    d = p[p["month"].ge("2025-01") & p["eligible"] & p["is_training_eligible"]].copy()
    d["z"] = d["spend_rub"] - d["organic_monthly_spend_rub"]
    d["active"] = d["organic_monthly_spend_rub"].gt(0)
    ctrl = (
        d[~d["is_treated"]]
        .groupby(["month", "category_id", "active"])["z"]
        .mean()
        .rename("cz")
        .reset_index()
    )
    t = d[d["is_treated"]].merge(ctrl, on=["month", "category_id", "active"], how="inner")
    t["effect"] = t["z"] - t["cz"]
    t["v"] = t["category_id"].map(cats["m_c"]) * t["effect"] - t["cashback_rub"]
    return t, activity


class Bootstrap:
    """Пуассоновские веса клиентов: одни и те же для всех предложений и периодов."""

    def __init__(self, users: np.ndarray, n: int = N_BOOT, seed: int = SEED) -> None:
        rng = np.random.default_rng(seed)
        self.index = pd.Series(np.arange(len(users)), index=users)
        self.w = rng.poisson(1.0, size=(len(users), n)).astype(float)

    def layer(self, rows: pd.DataFrame) -> tuple[float, np.ndarray, int]:
        """Точечная прибыль слоя на клиента-месяц и её бутстрэп-распределение."""
        n = len(rows)
        if n < MIN_LAYER_ROWS:
            return np.nan, np.full(self.w.shape[1], np.nan), n
        agg = rows.groupby("user_id")["v"].agg(["sum", "count"])
        w = self.w[self.index.loc[agg.index].to_numpy()]
        num = w.T @ agg["sum"].to_numpy()
        den = w.T @ agg["count"].to_numpy()
        with np.errstate(invalid="ignore", divide="ignore"):
            draws = np.where(den > 0, num / den, np.nan)
        return float(agg["sum"].sum() / agg["count"].sum()), draws, n


def evaluate(
    path: Path,
    treated: pd.DataFrame,
    activity: pd.DataFrame,
    boot: Bootstrap,
    candidates: bool = False,
) -> tuple[pd.DataFrame, np.ndarray]:
    """Предложения снимка (или поддержанные кандидаты с прибылью > 0) и бутстрэп суммы."""
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if candidates:
        recs = pd.read_parquet(path / "candidates.parquet")
        recs = recs[recs["is_supported"].astype(bool) & recs["incremental_profit_rub"].gt(0)]
    else:
        recs = pd.read_parquet(path / "recommendations.parquet")
        recs = recs[recs["is_selected"].astype(bool)]
    segments = pd.read_parquet(path / "segments.parquet")[["user_id", "segment_id"]]
    g, total = score_offers(recs, treated, segments, activity, boot)
    g.insert(0, "ml2_run_id", manifest.get("input_run_id"))
    g.insert(0, "run_id", manifest["run_id"])
    return g, total


def score_offers(
    recs: pd.DataFrame,
    treated: pd.DataFrame,
    segments: pd.DataFrame,
    activity: pd.DataFrame,
    boot: Bootstrap,
) -> tuple[pd.DataFrame, np.ndarray]:
    """Прибыль предложений по истории (₽ за квартал) и бутстрэп суммы.

    recs: segment_id, category_id, category_name, rate_pct, n_clients, nominal_cost_rub,
    incremental_profit_rub (прогноз модели; для чужих политик можно 0).
    """
    seg_of = treated.merge(segments, on="user_id", how="left")
    rows, total = [], np.zeros(boot.w.shape[1])
    for r in recs.itertuples():
        pool = seg_of[(seg_of["category_id"] == r.category_id) & (seg_of["rate_pct"] == r.rate_pct)]
        own = pool[pool["segment_id"] == r.segment_id]
        scope = "сегмент" if len(own) >= MIN_SEGMENT_ROWS else "категория"
        base = own if scope == "сегмент" else pool
        p_a, d_a, n_a = boot.layer(base[base["active"]])
        p_i, d_i, n_i = boot.layer(base[~base["active"]])

        members = segments.loc[segments["segment_id"] == r.segment_id, "user_id"]
        act = activity[activity["category_id"] == r.category_id].set_index("user_id")["active"]
        w_a = float(act.reindex(members).fillna(False).mean())
        w_i = 1.0 - w_a
        # Неоценённый неактивный слой: у ML2 uplift = 0, выплаты с малой базы — берём 0.
        if np.isnan(p_i):
            p_i_used, d_i_used = 0.0, np.zeros_like(d_a)
        else:
            p_i_used, d_i_used = p_i, np.nan_to_num(d_i, nan=p_i)
        months = 3 * int(r.n_clients)
        if np.isnan(p_a):
            hist, draws = np.nan, np.zeros_like(d_a)
        else:
            hist = months * (w_a * p_a + w_i * p_i_used)
            draws = months * (w_a * np.nan_to_num(d_a, nan=p_a) + w_i * d_i_used)
        total += draws
        low, high = (np.nan, np.nan) if np.isnan(hist) else np.percentile(draws, [2.5, 97.5])
        model = float(r.incremental_profit_rub)
        if np.isnan(hist):
            verdict = "нет истории"
        elif high < 0:
            verdict = BAD[0]
        elif hist < 0 < model:
            verdict = BAD[1]
        elif low > 0:
            verdict = "подтверждено"
        else:
            verdict = "не опровергнуто"
        rows.append(
            {
                "segment_id": int(r.segment_id),
                "category_id": int(r.category_id),
                "category_name": r.category_name,
                "rate_pct": int(r.rate_pct),
                "n_clients": int(r.n_clients),
                "nominal_cost_rub": float(r.nominal_cost_rub),
                "model_profit_rub": model,
                "history_scope": scope,
                "active_share": w_a,
                "hist_active_profit_cm_rub": p_a,
                "hist_active_rows": n_a,
                "hist_inactive_profit_cm_rub": p_i,
                "hist_inactive_rows": n_i,
                "hist_profit_rub": hist,
                "hist_profit_low_rub": float(low),
                "hist_profit_high_rub": float(high),
                "verdict": verdict,
            }
        )
    return pd.DataFrame(rows), total


def summarize(g: pd.DataFrame, total: np.ndarray, budget: dict) -> dict:
    hist = float(g["hist_profit_rub"].fillna(0).sum())
    low, high = np.percentile(total, [2.5, 97.5])
    bad = g["verdict"].isin(BAD)
    return {
        "run_id": g["run_id"].iloc[0],
        "ml2_run_id": g["ml2_run_id"].iloc[0],
        "n_offers": len(g),
        "n_clients": int(budget["n_clients_covered"]),
        "nominal_cost_rub": float(g["nominal_cost_rub"].sum()),
        "model_profit_rub": float(g["model_profit_rub"].sum()),
        "hist_profit_rub": hist,
        "hist_profit_low_rub": float(low),
        "hist_profit_high_rub": float(high),
        "prob_positive": float((total > 0).mean()),
        "n_bad_offers": int(bad.sum()),
        "n_no_history": int((g["verdict"] == "нет истории").sum()),
        "bad_offers": "; ".join(
            f"сегм.{r.segment_id} {r.category_name} {r.rate_pct}%" for r in g[bad].itertuples()
        ),
        "gate_passed": bool(hist > 0 and not bad.any()),
    }


def chart(periods: pd.DataFrame, path: Path) -> None:
    runs = list(dict.fromkeys(periods["run_id"]))
    fig, ax = plt.subplots(figsize=(10, 4))
    x = np.arange(len(runs))
    first = periods.drop_duplicates("run_id").set_index("run_id").loc[runs]
    ax.bar(x - 0.3, first["model_profit_rub"] / 1e3, 0.2, label="Прогноз модели", color="#FFDD2D")
    colors = {"2025": "#6B7280", "train": "#9AA0A6", "holdout": "#2F80ED"}
    for i, key in enumerate(PERIODS):
        s = periods[periods["period"] == key].set_index("run_id").loc[runs]
        err = np.vstack(
            [
                s["hist_profit_rub"] - s["hist_profit_low_rub"],
                s["hist_profit_high_rub"] - s["hist_profit_rub"],
            ]
        )
        ax.bar(
            x - 0.1 + 0.2 * i,
            s["hist_profit_rub"] / 1e3,
            0.2,
            yerr=err / 1e3,
            capsize=3,
            label=f"История: {PERIODS[key][2]}",
            color=colors[key],
        )
    ax.axhline(0, color="#333", lw=0.8)
    ax.set_xticks(x, [f"{r}\n{n} предл." for r, n in zip(runs, first["n_offers"])], fontsize=9)
    ax.set_ylabel("Прибыль за квартал, тыс. ₽")
    ax.legend(frameon=False, fontsize=8, loc="upper right")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def offer_table(g: pd.DataFrame) -> list[str]:
    lines = [
        "| Сегм. | Категория | Ставка | Клиентов | Активны в кат. | Прогноз, ₽ | История, ₽ | "
        "95% ДИ, ₽ | Акт. слой, ₽/кл-мес (n) | Неакт. слой, ₽/кл-мес (n) | Оценка по | Вердикт |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in g.itertuples():
        lines.append(
            f"| {r.segment_id} | {r.category_name} | {r.rate_pct}% | {fmt(r.n_clients)} | "
            f"{r.active_share:.0%} | {fmt(r.model_profit_rub)} | {fmt(r.hist_profit_rub)} | "
            f"{fmt(r.hist_profit_low_rub)} … {fmt(r.hist_profit_high_rub)} | "
            f"{fmt(r.hist_active_profit_cm_rub, 1)} ({r.hist_active_rows}) | "
            f"{fmt(r.hist_inactive_profit_cm_rub, 1)} ({r.hist_inactive_rows}) | "
            f"{r.history_scope} | {r.verdict} |"
        )
    return lines


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--snapshot", type=Path, action="append", required=True)
    p.add_argument("--data", type=Path, default=Path("hackathon_cashback"))
    p.add_argument("--processed", type=Path, default=Path("data/processed"))
    p.add_argument("--out", type=Path, default=Path("artifacts/analytics"))
    a = p.parse_args()

    cats = pd.read_csv(a.data / "categories.csv", sep=";").set_index("category_id")
    treated, activity = load_history(a.processed, cats)
    boot = Bootstrap(np.sort(treated["user_id"].unique()))

    offers_main, periods = [], []
    for snap in a.snapshot:
        budget = json.loads((snap / "budget_summary.json").read_text(encoding="utf-8"))
        for key, (start, end, _) in PERIODS.items():
            part = treated[treated["month"].between(start, end)]
            g, total = evaluate(snap, part, activity, boot)
            periods.append({"period": key, **summarize(g, total, budget)})
            if key == MAIN_PERIOD:
                offers_main.append(g)
    offers = pd.concat(offers_main, ignore_index=True)
    periods = pd.DataFrame(periods)
    summary = periods[periods["period"] == MAIN_PERIOD].reset_index(drop=True)
    holdout = periods[periods["period"] == "holdout"].set_index("run_id")
    passed = summary[summary["gate_passed"]]
    best = passed.sort_values("hist_profit_low_rub", ascending=False).head(1)
    recommended = best["run_id"].iloc[0] if len(best) else None

    # Скрининг кандидатов последнего снимка: список сценариев для исключения в ML2/BE.
    screen, _ = evaluate(a.snapshot[-1], treated, activity, boot, candidates=True)
    exclude = screen[screen["verdict"].isin(BAD)]

    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "charts").mkdir(exist_ok=True)
    offers.to_parquet(a.out / "strategy_gate.parquet", index=False)
    periods.to_parquet(a.out / "strategy_gate_periods.parquet", index=False)
    exclude[
        [
            "run_id",
            "segment_id",
            "category_id",
            "category_name",
            "rate_pct",
            "model_profit_rub",
            "hist_profit_rub",
            "hist_profit_high_rub",
            "verdict",
        ]
    ].to_csv(a.out / "history_screen_exclusions.csv", index=False, sep=";")
    chart(periods, a.out / "charts" / "strategy_gate.png")
    result = {
        "recommended_run_id": recommended,
        "rule": "проходит: оценка по истории 2025 > 0 и нет предложений «убыточно» или "
        "«конфликт»; из прошедших — максимум нижней границы 95% ДИ",
        "interval_method": f"пуассоновский бутстрэп по клиентам, {N_BOOT} повторов",
        "screened_run_id": screen["run_id"].iloc[0] if len(screen) else None,
        "screened_candidates": int(len(screen)),
        "excluded_candidates": int(len(exclude)),
        "snapshots": json.loads(summary.to_json(orient="records", force_ascii=False)),
        "periods": json.loads(periods.to_json(orient="records", force_ascii=False)),
    }
    (a.out / "strategy_gate.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    lines = [
        "# Ворота качества стратегий (T12)",
        "",
        "Скрипт: `notebooks/t12_strategy_gate.py`. Сравнивает снимки BE по истории кампаний 2025.",
        "Прогноз модели — Q4 2025; оценка по истории — та же стратегия на эффектах 2025 года,",
        "в пересчёте на квартал (прибыль на клиента-месяц × клиенты × 3).",
        f"Интервалы — пуассоновский бутстрэп по клиентам ({N_BOOT} повторов).",
        "",
        "**Правило выбора.** Снимок проходит, если оценка по истории 2025 > 0 и нет предложений",
        "«убыточно по истории» (верхняя граница 95% ДИ < 0) или «конфликт с моделью» (модель > 0,",
        "история < 0). Из прошедших выбирается снимок с максимальной нижней границей 95% ДИ.",
        "",
        f"**Рекомендация:** `{recommended or 'ни один снимок не прошёл'}`.",
        "",
        "## 1. Снимки (история 2025)",
        "",
        "| Снимок | ML2 | Предл. | Клиентов | Номинал, ₽ | Прогноз, ₽ | История, ₽ | 95% ДИ, ₽ "
        "| P(> 0) | Проблемные | Проходит |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in summary.itertuples():
        lines.append(
            f"| `{r.run_id}` | `{r.ml2_run_id}` | {r.n_offers} | {fmt(r.n_clients)} | "
            f"{fmt(r.nominal_cost_rub)} | {fmt(r.model_profit_rub)} | {fmt(r.hist_profit_rub)} | "
            f"{fmt(r.hist_profit_low_rub)} … {fmt(r.hist_profit_high_rub)} | "
            f"{r.prob_positive:.0%} | {r.bad_offers or '—'} | {'✅' if r.gate_passed else '❌'} |"
        )
    lines += [
        "",
        "## 2. По периодам",
        "",
        "Модель ML2 обучалась на январе–июле 2025 (валидация — июль). **Август–сентябрь — "
        "независимая проверка**: там оценка честнее, но наблюдений меньше и интервал шире.",
        "",
        "| Снимок | Период | История, ₽ | 95% ДИ, ₽ | P(> 0) | Без истории | Проблемные |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in periods.itertuples():
        lines.append(
            f"| `{r.run_id}` | {PERIODS[r.period][2]} | {fmt(r.hist_profit_rub)} | "
            f"{fmt(r.hist_profit_low_rub)} … {fmt(r.hist_profit_high_rub)} | "
            f"{r.prob_positive:.0%} | {r.n_no_history} | {r.bad_offers or '—'} |"
        )
    lines += [
        "",
        "«Без истории» — предложения, у которых в периоде < 10 назначений в активном слое; "
        "в сумму периода они входят нулём.",
    ]
    if recommended:
        h = holdout.loc[recommended]
        lines += [
            "",
            f"Для `{recommended}` на независимых авг–сен: {fmt(h['hist_profit_rub'])} ₽ за квартал "
            f"(95% ДИ {fmt(h['hist_profit_low_rub'])} … {fmt(h['hist_profit_high_rub'])} ₽), "
            f"вероятность прибыли {h['prob_positive']:.0%}.",
        ]
    lines += [
        "",
        "![Прогноз и история по периодам](charts/strategy_gate.png)",
        "",
        "## 3. Скрининг кандидатов последнего снимка",
        "",
        f"Проверено поддержанных кандидатов с прогнозной прибылью > 0: {len(screen)}. "
        f"Рекомендовано исключить: {len(exclude)} — список в `history_screen_exclusions.csv` "
        "(передать ML2 как `is_supported=false`, причина `history_screen`).",
        "",
    ]
    if len(exclude):
        lines += [
            "| Сегм. | Категория | Ставка | Прогноз, ₽ | История, ₽ | Вердикт |",
            "|---|---|---|---|---|---|",
        ]
        lines += [
            f"| {r.segment_id} | {r.category_name} | {r.rate_pct}% | {fmt(r.model_profit_rub)} | "
            f"{fmt(r.hist_profit_rub)} | {r.verdict} |"
            for r in exclude.itertuples()
        ]
    lines += ["", "## 4. Выбранные предложения (история 2025)", ""]
    for run_id, g in offers.groupby("run_id", sort=False):
        lines += [f"### `{run_id}`", "", *offer_table(g), ""]
    lines += [
        "## Ограничения",
        "",
        f"- Если в сегменте < {MIN_SEGMENT_ROWS} исторических назначений категории и ставки, "
        "используется оценка по всем сегментам («категория»).",
        f"- Слой с < {MIN_LAYER_ROWS} назначениями не оценивается; для неактивного слоя тогда "
        "берётся 0 (как `baseline_only` у ML2: прироста нет, выплаты с малой базы).",
        "- Бутстрэп учитывает повторы клиентов, но не ошибку оценки средней у контроля "
        "(контроль в 10–60 раз больше получателей).",
        "- Оценки за весь 2025 и январь–июль не независимы от модели: она обучалась на этих "
        "месяцах. Независима только оценка за август–сентябрь.",
        "- История 2025 — эффект при историческом таргетинге; в Q4 сегмент получает ставку "
        "целиком.",
        "",
    ]
    (a.out / "strategy_gate.md").write_text("\n".join(lines), encoding="utf-8")
    print(
        periods[
            [
                "run_id",
                "period",
                "hist_profit_rub",
                "hist_profit_low_rub",
                "hist_profit_high_rub",
                "prob_positive",
                "n_bad_offers",
            ]
        ]
        .round(0)
        .to_string()
    )
    print("recommended:", recommended)


if __name__ == "__main__":
    main()
