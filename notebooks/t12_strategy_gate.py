"""T12. Ворота качества для стратегий: сравнение снимков BE по истории кампаний 2025.

Для каждого выбранного предложения (сегмент × категория × ставка) считает прибыль по истории
отдельно для слоёв «активен в категории в 2024» и «неактивен», взвешивает их долями этих слоёв
в сегменте и сравнивает с прогнозом модели. Даёт вердикт по каждому предложению и по снимку.

Метод слоя (как в T5/T8): получатели ставки vs контроль без назначения в том же месяце,
категории и слое активности; эффект = (траты − собственная база 2024) − то же у контроля;
прибыль = m_c × эффект − фактический кешбэк.

Запуск из корня репозитория:
    python notebooks/t12_strategy_gate.py --snapshot <путь1> [--snapshot <путь2> ...]
Выход: artifacts/analytics/strategy_gate.md, strategy_gate.json, strategy_gate.parquet,
charts/strategy_gate.png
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
Z = 1.96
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


def fmt(x: float, d: int = 0) -> str:
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "—"
    return f"{x:,.{d}f}".replace(",", " ")


def load_history(processed: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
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
    treated = d[d["is_treated"]].merge(ctrl, on=["month", "category_id", "active"], how="inner")
    treated["effect"] = treated["z"] - treated["cz"]
    return treated, activity


def layer_profit(rows: pd.DataFrame, m_c: float) -> tuple[float, float, int]:
    if len(rows) < MIN_LAYER_ROWS:
        return np.nan, np.nan, len(rows)
    v = m_c * rows["effect"] - rows["cashback_rub"]
    return float(v.mean()), float(v.std(ddof=1) / np.sqrt(len(v))), len(v)


def evaluate_snapshot(
    path: Path,
    treated: pd.DataFrame,
    activity: pd.DataFrame,
    cats: pd.DataFrame,
    candidates: bool = False,
) -> pd.DataFrame:
    """Выбранные предложения снимка или (candidates=True) все поддержанные кандидаты с прибылью > 0."""
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if candidates:
        recs = pd.read_parquet(path / "candidates.parquet")
        recs = recs[recs["is_supported"].astype(bool) & recs["incremental_profit_rub"].gt(0)]
    else:
        recs = pd.read_parquet(path / "recommendations.parquet")
        recs = recs[recs["is_selected"].astype(bool)]
    segments = pd.read_parquet(path / "segments.parquet")[["user_id", "segment_id"]]
    seg_of = treated.merge(segments, on="user_id", how="left")
    rows = []
    for r in recs.itertuples():
        m_c = float(cats.loc[r.category_id, "m_c"])
        pool = seg_of[(seg_of["category_id"] == r.category_id) & (seg_of["rate_pct"] == r.rate_pct)]
        own = pool[pool["segment_id"] == r.segment_id]
        scope = "сегмент" if len(own) >= MIN_SEGMENT_ROWS else "категория"
        base = own if scope == "сегмент" else pool
        p_a, se_a, n_a = layer_profit(base[base["active"]], m_c)
        p_i, se_i, n_i = layer_profit(base[~base["active"]], m_c)

        members = segments.loc[segments["segment_id"] == r.segment_id, "user_id"]
        act = activity[(activity["category_id"] == r.category_id)].set_index("user_id")["active"]
        w_a = float(act.reindex(members).fillna(False).mean())
        w_i = 1.0 - w_a
        # Неоценённый неактивный слой: в модели uplift = 0, выплаты с малой базы — берём 0.
        p_i_used = 0.0 if np.isnan(p_i) else p_i
        se_i_used = 0.0 if np.isnan(se_i) else se_i
        months = 3 * int(r.n_clients)
        if np.isnan(p_a):
            hist, hist_se = np.nan, np.nan
        else:
            hist = months * (w_a * p_a + w_i * p_i_used)
            hist_se = months * float(np.sqrt((w_a * se_a) ** 2 + (w_i * se_i_used) ** 2))
        low, high = hist - Z * hist_se, hist + Z * hist_se
        model = float(r.incremental_profit_rub)
        if np.isnan(hist):
            verdict = "нет истории"
        elif high < 0:
            verdict = "убыточно по истории"
        elif hist < 0 < model:
            verdict = "конфликт с моделью"
        elif low > 0:
            verdict = "подтверждено"
        else:
            verdict = "не опровергнуто"
        rows.append(
            {
                "run_id": manifest["run_id"],
                "ml2_run_id": manifest.get("input_run_id"),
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
                "hist_profit_low_rub": low,
                "hist_profit_high_rub": high,
                "verdict": verdict,
            }
        )
    return pd.DataFrame(rows)


def summarize(offers: pd.DataFrame, budgets: dict) -> pd.DataFrame:
    out = []
    for run_id, g in offers.groupby("run_id", sort=False):
        se = ((g["hist_profit_high_rub"] - g["hist_profit_rub"]) / Z).fillna(0)
        total_se = float(np.sqrt((se**2).sum()))
        hist = float(g["hist_profit_rub"].fillna(0).sum())
        bad = g["verdict"].isin(["убыточно по истории", "конфликт с моделью"])
        out.append(
            {
                "run_id": run_id,
                "ml2_run_id": g["ml2_run_id"].iloc[0],
                "n_offers": len(g),
                "n_clients": int(budgets[run_id]["n_clients_covered"]),
                "nominal_cost_rub": float(g["nominal_cost_rub"].sum()),
                "model_profit_rub": float(g["model_profit_rub"].sum()),
                "hist_profit_rub": hist,
                "hist_profit_low_rub": hist - Z * total_se,
                "hist_profit_high_rub": hist + Z * total_se,
                "n_bad_offers": int(bad.sum()),
                "bad_offers": "; ".join(
                    f"сегм.{r.segment_id} {r.category_name} {r.rate_pct}%"
                    for r in g[bad].itertuples()
                ),
                "gate_passed": bool(hist > 0 and not bad.any()),
            }
        )
    return pd.DataFrame(out)


def chart(summary: pd.DataFrame, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(9, 3.8))
    x = np.arange(len(summary))
    ax.bar(x - 0.2, summary["model_profit_rub"] / 1e3, 0.4, label="Прогноз модели", color="#FFDD2D")
    err = (summary["hist_profit_high_rub"] - summary["hist_profit_rub"]) / 1e3
    ax.bar(
        x + 0.2,
        summary["hist_profit_rub"] / 1e3,
        0.4,
        yerr=err,
        capsize=4,
        label="Оценка по истории 2025 (95% ДИ)",
        color="#9AA0A6",
    )
    ax.axhline(0, color="#333", lw=0.8)
    ax.set_xticks(x, [f"{r}\n{n} предл." for r, n in zip(summary["run_id"], summary["n_offers"])])
    ax.set_ylabel("Прибыль за квартал, тыс. ₽")
    ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--snapshot", type=Path, action="append", required=True)
    p.add_argument("--data", type=Path, default=Path("hackathon_cashback"))
    p.add_argument("--processed", type=Path, default=Path("data/processed"))
    p.add_argument("--out", type=Path, default=Path("artifacts/analytics"))
    a = p.parse_args()

    cats = pd.read_csv(a.data / "categories.csv", sep=";").set_index("category_id")
    treated, activity = load_history(a.processed)
    offers = pd.concat(
        [evaluate_snapshot(s, treated, activity, cats) for s in a.snapshot], ignore_index=True
    )
    budgets = {}
    for s in a.snapshot:
        run_id = json.loads((s / "manifest.json").read_text(encoding="utf-8"))["run_id"]
        budgets[run_id] = json.loads((s / "budget_summary.json").read_text(encoding="utf-8"))
    summary = summarize(offers, budgets)
    # Скрининг кандидатов последнего снимка: список сценариев для исключения в ML2/BE.
    screen = evaluate_snapshot(a.snapshot[-1], treated, activity, cats, candidates=True)
    exclude = screen[screen["verdict"].isin(["убыточно по истории", "конфликт с моделью"])]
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
    passed = summary[summary["gate_passed"]]
    best = passed.sort_values("hist_profit_low_rub", ascending=False).head(1)
    recommended = best["run_id"].iloc[0] if len(best) else None

    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "charts").mkdir(exist_ok=True)
    offers.to_parquet(a.out / "strategy_gate.parquet", index=False)
    chart(summary, a.out / "charts" / "strategy_gate.png")
    result = {
        "recommended_run_id": recommended,
        "rule": "проходит: оценка по истории > 0 и нет предложений «убыточно» или «конфликт»; "
        "из прошедших — максимум нижней границы 95% ДИ",
        "screened_run_id": screen["run_id"].iloc[0] if len(screen) else None,
        "screened_candidates": int(len(screen)),
        "excluded_candidates": int(len(exclude)),
        "snapshots": json.loads(summary.to_json(orient="records", force_ascii=False)),
    }
    (a.out / "strategy_gate.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    lines = [
        "# Ворота качества стратегий (T12)",
        "",
        "Скрипт: `notebooks/t12_strategy_gate.py`. Сравнивает снимки BE по истории кампаний 2025.",
        "Прогноз модели — Q4 2025; оценка по истории — та же стратегия на эффектах 2025 года.",
        "",
        "**Правило выбора.** Снимок проходит, если оценка по истории > 0 и нет предложений",
        "«убыточно по истории» (верхняя граница 95% ДИ < 0) или «конфликт с моделью» (модель > 0,",
        "история < 0). Из прошедших выбирается снимок с максимальной нижней границей 95% ДИ.",
        "",
        f"**Рекомендация:** `{recommended or 'ни один снимок не прошёл'}`.",
        "",
        "## 1. Снимки",
        "",
        "| Снимок | ML2 | Предл. | Клиентов | Номинал, ₽ | Прогноз, ₽ | История, ₽ | 95% ДИ, ₽ "
        "| Проблемные | Проходит |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in summary.itertuples():
        lines.append(
            f"| `{r.run_id}` | `{r.ml2_run_id}` | {r.n_offers} | {fmt(r.n_clients)} | "
            f"{fmt(r.nominal_cost_rub)} | {fmt(r.model_profit_rub)} | {fmt(r.hist_profit_rub)} | "
            f"{fmt(r.hist_profit_low_rub)} … {fmt(r.hist_profit_high_rub)} | "
            f"{r.bad_offers or '—'} | {'✅' if r.gate_passed else '❌'} |"
        )
    lines += [
        "",
        "![Прогноз и история](charts/strategy_gate.png)",
        "",
        "## 2. Скрининг кандидатов последнего снимка",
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
    lines += ["", "## 3. Выбранные предложения", ""]
    for run_id, g in offers.groupby("run_id", sort=False):
        lines += [
            f"### `{run_id}`",
            "",
            "| Сегм. | Категория | Ставка | Клиентов | Активны в кат. | Прогноз, ₽ | "
            "История, ₽ | 95% ДИ, ₽ | Акт. слой, ₽/кл-мес (n) | Неакт. слой, ₽/кл-мес (n) "
            "| Оценка по | Вердикт |",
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
        lines.append("")
    lines += [
        "## Ограничения",
        "",
        f"- Если в сегменте < {MIN_SEGMENT_ROWS} исторических назначений категории и ставки, "
        "используется оценка по всем сегментам («категория»).",
        f"- Слой с < {MIN_LAYER_ROWS} назначениями не оценивается; для неактивного слоя тогда "
        "берётся 0 (как `baseline_only` у ML2: прироста нет, выплаты с малой базы).",
        "- Интервалы не учитывают повторы клиентов по месяцам и ошибку оценки контроля — "
        "они занижены.",
        "- История 2025 — это эффект при историческом таргетинге; в Q4 сегмент получает ставку "
        "целиком.",
        "",
    ]
    (a.out / "strategy_gate.md").write_text("\n".join(lines), encoding="utf-8")
    print(summary.to_string())
    print("recommended:", recommended)


if __name__ == "__main__":
    main()
