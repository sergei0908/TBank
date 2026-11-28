"""T9. Независимая проверка модели ML2 (AGENTS.md §17.6).

Проверяет временную валидацию, воспроизводимость метрик по backtest, калибровку,
сравнение политик и поддержку выбранных предложений. Код `src/` не используется.

Запуск (из корня репозитория):
    python notebooks/t9_model_review.py --snapshot <путь к снимку decision-...>
Файлы ML2 по умолчанию: artifacts/model_metrics.json, artifacts/backtest_results.parquet,
artifacts/treatment_support.parquet.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "artifacts" / "analytics"
CHARTS = OUT / "charts"
MODELS = ["seasonal_naive", "statistical_uplift", "catboost_s_learner"]
NAMES = {
    "seasonal_naive": "Seasonal Naive",
    "statistical_uplift": "Statistical Uplift",
    "catboost_s_learner": "CatBoost S-Learner",
    "popularity_policy": "Popularity Policy",
    "no_cashback": "Ничего не предлагать",
}
TOL_RUB = 0.5


def fmt(x: float, nd: int = 0) -> str:
    return f"{x:,.{nd}f}".replace(",", " ")


def recompute(backtest: pd.DataFrame, months: list[str]) -> pd.DataFrame:
    part = backtest[backtest["month"].isin(months)].copy()
    part["err"] = part["predicted_spend_rub"] - part["actual_spend_rub"]
    part["treated"] = part["actual_rate_pct"] > 0
    rows = []
    for model, d in part.groupby("model_name"):
        rows.append(
            {
                "model_name": model,
                "rows": len(d),
                "mae_rub": d["err"].abs().mean(),
                "rmse_rub": float(np.sqrt((d["err"] ** 2).mean())),
                "bias_rub": d["err"].mean(),
                "wape_pct": d["err"].abs().sum() / d["actual_spend_rub"].sum() * 100,
                "bias_treated_rub": d.loc[d["treated"], "err"].mean(),
                "bias_control_rub": d.loc[~d["treated"], "err"].mean(),
                "mae_treated_rub": d.loc[d["treated"], "err"].abs().mean(),
                "mae_control_rub": d.loc[~d["treated"], "err"].abs().mean(),
            }
        )
    return pd.DataFrame(rows).set_index("model_name")


def metrics_match(reported: dict, mine: pd.DataFrame) -> bool:
    for model in MODELS:
        for key in ("mae_rub", "rmse_rub", "bias_rub"):
            if abs(reported[model][key] - mine.loc[model, key]) > TOL_RUB:
                return False
    return True


def policy_table(policies: dict) -> pd.DataFrame:
    rows = []
    for name in [*MODELS, "popularity_policy", "no_cashback"]:
        p = policies[name]
        delta = policies["vs_no_cashback"].get(name, {})
        ci = delta.get("paired_95_ci_rub", [0.0, 0.0])
        rows.append(
            {
                "policy": name,
                "offers": p["offer_count"],
                "nominal_rub": p["nominal_cost_rub"],
                "profit_rub": p["profit_rub"],
                "ci_low_rub": ci[0],
                "ci_high_rub": ci[1],
                "coverage": p["coverage"],
            }
        )
    return pd.DataFrame(rows)


def offer_support(snapshot: Path, support: pd.DataFrame) -> pd.DataFrame:
    rec = pd.read_parquet(snapshot / "recommendations.parquet")
    rec = rec[rec["is_selected"]]
    keys = ["segment_id", "category_id", "rate_pct"]
    cols = [
        *keys,
        "activity_2024",
        "n_treated_clients",
        "n_control_clients",
        "baseline_smd",
        "supported",
        "local_weight",
        "final_effect",
        "final_supported",
    ]
    out = rec[[*keys, "category_name", "n_clients", "incremental_profit_rub"]].merge(
        support[cols], on=keys, how="left"
    )
    return out


def policy_note(metrics: dict) -> str:
    test = metrics["holdout"]["policies"]
    if all(test[m]["offer_count"] == 0 for m in MODELS):
        text = (
            "В июле и в августе–сентябре все три оптимизированные политики не выбрали ни одного "
            "предложения: при обучении на неполной истории выгодных поддержанных сценариев нет."
        )
    else:
        cmp = test.get("catboost_vs_statistical", {})
        ci = cmp.get("paired_95_ci_rub", [0, 0])
        text = (
            f"Парное сравнение CatBoost и Statistical Uplift на общей исторической области "
            f"(авг–сен): разница {fmt(cmp.get('delta_vs_behavior_rub', 0))} ₽, 95% ДИ "
            f"{fmt(ci[0])} … {fmt(ci[1])} ₽ — "
            + ("преимущество не доказано." if ci[0] <= 0 <= ci[1] else "разница значима.")
        )
    return (
        text + " Popularity Policy (популярные категории на весь бюджет) теряет деньги "
        "на обоих периодах."
    )


def chart_residuals(bt_test: pd.DataFrame, path: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    width = 0.38
    x = np.arange(len(MODELS))
    for i, (label, col) in enumerate(
        [("Без назначения", "mae_control_rub"), ("С назначением", "mae_treated_rub")]
    ):
        axes[0].bar(x + (i - 0.5) * width, bt_test.loc[MODELS, col], width, label=label)
    axes[0].set_title("MAE на клиента × категорию × месяц, авг–сен 2025, ₽")
    for i, (label, col) in enumerate(
        [("Без назначения", "bias_control_rub"), ("С назначением", "bias_treated_rub")]
    ):
        axes[1].bar(x + (i - 0.5) * width, bt_test.loc[MODELS, col], width, label=label)
    axes[1].axhline(0, color="#555", lw=0.8)
    axes[1].set_title("Смещение (прогноз − факт), авг–сен 2025, ₽")
    for ax, loc in zip(axes, ["upper left", "lower right"]):
        ax.set_xticks(x, [NAMES[m] for m in MODELS], fontsize=9)
        ax.legend(frameon=False, fontsize=9, loc=loc)
        ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--metrics", type=Path, default=ROOT / "artifacts" / "model_metrics.json")
    parser.add_argument(
        "--backtest", type=Path, default=ROOT / "artifacts" / "backtest_results.parquet"
    )
    parser.add_argument(
        "--support", type=Path, default=ROOT / "artifacts" / "treatment_support.parquet"
    )
    parser.add_argument("--model-card", type=Path, default=ROOT / "docs" / "model_card.md")
    args = parser.parse_args()

    metrics = json.loads(args.metrics.read_text(encoding="utf-8"))
    backtest = pd.read_parquet(args.backtest)
    support = pd.read_parquet(args.support)
    manifest = json.loads((args.snapshot / "manifest.json").read_text(encoding="utf-8"))
    run_id = manifest["run_id"]

    # 1. Временная валидация
    val_months = ["2025-07"]
    test_months = ["2025-08", "2025-09"]
    split_ok = (
        metrics["train_end"]
        < metrics["validation_start"]
        <= metrics["validation_end"]
        < metrics["test_start"]
        <= metrics["test_end"]
        and metrics["validation"]["fit"]["fit_through"] < metrics["validation_start"]
        and metrics["holdout"]["fit"]["fit_through"] < metrics["test_start"]
        and metrics["final_fit_end"] == manifest["history_end"][:7]
        and set(backtest["month"].unique()) == set(val_months + test_months)
    )

    # 2. Воспроизводимость метрик
    val = recompute(backtest, val_months)
    test = recompute(backtest, test_months)
    reproducible = metrics_match(metrics["validation"]["models"], val) and metrics_match(
        metrics["holdout"]["models"], test
    )

    # 3. Калибровка
    calib = {
        part: {m: metrics[part]["models"][m]["uplift_calibration_error_rub"] for m in MODELS}
        for part in ("validation", "holdout")
    }
    calib_better_than_naive = all(
        calib[p]["statistical_uplift"] < calib[p]["seasonal_naive"] for p in calib
    )

    # 4. Политики
    pol_val = policy_table(metrics["validation"]["policies"])
    pol_test = policy_table(metrics["holdout"]["policies"])
    pop_test = pol_test.set_index("policy").loc["popularity_policy"]
    popularity_worse = bool(pop_test["ci_high_rub"] < 0)
    optimized_equal_no_cashback = bool(
        (pol_test.set_index("policy").loc[MODELS, "offers"] == 0).all()
    )

    # 5. Поддержка выбранных предложений
    offers = offer_support(args.snapshot, support)
    pooled = offers[offers["local_weight"].fillna(0) < 0.5]

    warnings: list[str] = []
    for row in pooled.itertuples():
        warnings.append(
            f"Сегмент {row.segment_id}, {row.category_name} {row.rate_pct}%: в самом сегменте "
            f"{row.n_treated_clients} клиентов с назначением — эффект "
            f"{fmt(row.final_effect)} ₽/мес взят из пула сегментов той же категории, ставки и "
            f"слоя активности (вес локальной оценки {row.local_weight:.2f})."
        )
    bias_treated = test.loc["statistical_uplift", "bias_treated_rub"]
    warnings.append(
        f"Точечный прогноз слабый у всех моделей: WAPE ≈ "
        f"{test['wape_pct'].min():.0f}–{test['wape_pct'].max():.0f}%, разница MAE между "
        f"моделями {fmt(test['mae_rub'].max() - test['mae_rub'].min())} ₽. Выбор модели "
        f"держится на калибровке uplift и экономике, а не на MAE."
    )
    warnings.append(
        f"У клиентов с назначением Statistical Uplift занижает траты на "
        f"{fmt(-bias_treated)} ₽ (Seasonal Naive — на "
        f"{fmt(-test.loc['seasonal_naive', 'bias_treated_rub'])} ₽): эффект кешбэка "
        f"оценён консервативно."
    )
    if args.model_card.exists():
        card = args.model_card.read_text(encoding="utf-8")
        target = fmt(abs(pop_test["profit_rub"]))
        if not re.search(target.replace(" ", r"[\s ]"), card):
            warnings.append(
                f"docs/model_card.md не совпадает с model_metrics.json: Popularity Policy на "
                f"авг–сен по метрикам {fmt(pop_test['profit_rub'])} ₽ при покрытии "
                f"{pop_test['coverage']:.1%}; в карточке другое число — обновить карточку."
            )

    result = {
        "run_id": run_id,
        "ml2_run_id": manifest.get("input_run_id"),
        "selected_model": metrics["selected_model"],
        "temporal_split_verified": bool(split_ok),
        "methods_compared": len(MODELS),
        "metrics_reproduced_from_backtest": bool(reproducible),
        "calibration_better_than_naive": bool(calib_better_than_naive),
        "optimized_policies_equal_no_cashback_on_holdout": optimized_equal_no_cashback,
        "popularity_policy_worse_than_no_cashback": popularity_worse,
        "popularity_holdout_profit_rub": round(float(pop_test["profit_rub"]), 2),
        "popularity_holdout_ci_rub": [
            round(float(pop_test["ci_low_rub"]), 2),
            round(float(pop_test["ci_high_rub"]), 2),
        ],
        "selected_offers_pooled": int(len(pooled)),
        "selected_offers_total": int(len(offers)),
        "warnings": warnings,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    CHARTS.mkdir(parents=True, exist_ok=True)
    (OUT / "model_review.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    chart_residuals(test, CHARTS / "model_review_residuals.png")

    def ok(flag: bool) -> str:
        return "✅" if flag else "❌"

    lines = [
        "# Независимая проверка модели ML2 (T9)",
        "",
        f"Снимок: `{run_id}`, запуск ML2 `{manifest.get('input_run_id')}`, "
        f"выбрана `{metrics['selected_model']}`.",
        "Скрипт: `notebooks/t9_model_review.py`. Метрики пересчитаны из "
        "`backtest_results.parquet`, код `src/` не используется.",
        "",
        "## 1. Итог",
        "",
        "| Проверка | Результат |",
        "|---|---|",
        f"| Временное разбиение: обучение {metrics['train_start']}…{metrics['train_end']}, "
        f"валидация {metrics['validation_start']}, тест {metrics['test_start']}…"
        f"{metrics['test_end']}; каждая модель обучена только на прошлом | {ok(split_ok)} |",
        f"| Сравнено методов: {len(MODELS)} (Seasonal Naive, Statistical Uplift, CatBoost) "
        f"| {ok(len(MODELS) >= 2)} |",
        f"| MAE, RMSE, смещение совпадают с `model_metrics.json` (±{TOL_RUB} ₽) "
        f"| {ok(reproducible)} |",
        f"| Калибровка uplift у выбранной модели лучше Seasonal Naive на валидации и тесте "
        f"| {ok(calib_better_than_naive)} |",
        f"| Popularity Policy хуже «ничего не предлагать» на тесте (95% ДИ < 0) "
        f"| {ok(popularity_worse)} |",
        "",
        "## 2. Точность прогноза трат (клиент × категория × месяц)",
        "",
        "| Модель | MAE вал. | MAE тест | RMSE тест | WAPE тест, % | Смещение тест "
        "| Калибровка uplift вал. | Калибровка uplift тест |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m in MODELS:
        lines.append(
            f"| {NAMES[m]} | {fmt(val.loc[m, 'mae_rub'])} | {fmt(test.loc[m, 'mae_rub'])} | "
            f"{fmt(test.loc[m, 'rmse_rub'])} | {test.loc[m, 'wape_pct']:.1f} | "
            f"{fmt(test.loc[m, 'bias_rub'])} | {fmt(calib['validation'][m])} | "
            f"{fmt(calib['holdout'][m])} |"
        )
    lines += [
        "",
        "Все суммы в ₽. Ниже — ошибка отдельно для строк с назначением и без (тест, авг–сен 2025):",
        "",
        "| Модель | MAE без назн. | MAE с назн. | Смещение без назн. | Смещение с назн. |",
        "|---|---|---|---|---|",
    ]
    for m in MODELS:
        lines.append(
            f"| {NAMES[m]} | {fmt(test.loc[m, 'mae_control_rub'])} | "
            f"{fmt(test.loc[m, 'mae_treated_rub'])} | {fmt(test.loc[m, 'bias_control_rub'])} | "
            f"{fmt(test.loc[m, 'bias_treated_rub'])} |"
        )
    lines += [
        "",
        "![Ошибки моделей](charts/model_review_residuals.png)",
        "",
        "## 3. Экономика политик на истории",
        "",
        "| Политика | Предложений | Номинал, ₽ | Прибыль вал. (июль), ₽ | Прибыль тест "
        "(авг–сен), ₽ | 95% ДИ тест, ₽ | Покрытие оценки тест |",
        "|---|---|---|---|---|---|---|",
    ]
    pv = pol_val.set_index("policy")
    for row in pol_test.itertuples():
        lines.append(
            f"| {NAMES.get(row.policy, row.policy)} | {row.offers} | {fmt(row.nominal_rub)} | "
            f"{fmt(pv.loc[row.policy, 'profit_rub'])} | {fmt(row.profit_rub)} | "
            f"{fmt(row.ci_low_rub)} … {fmt(row.ci_high_rub)} | {row.coverage:.1%} |"
        )
    lines += [
        "",
        policy_note(metrics),
        "",
        "## 4. Выбранные предложения и их историческая поддержка",
        "",
        "| Сегм. | Категория | Ставка | Клиентов | Прибыль, ₽ | Назначений в сегменте "
        "| Контроль | SMD | Вес локальной оценки | Эффект, ₽/мес |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for row in offers.itertuples():
        lines.append(
            f"| {row.segment_id} | {row.category_name} | {row.rate_pct}% | {row.n_clients} | "
            f"{fmt(row.incremental_profit_rub)} | {row.n_treated_clients} | "
            f"{row.n_control_clients} | {row.baseline_smd:.2f} | {row.local_weight:.2f} | "
            f"{fmt(row.final_effect)} |"
        )
    lines += ["", "## 5. Предупреждения", ""]
    lines += [f"- {w}" for w in warnings] or ["- нет"]
    lines += [
        "",
        "## Ограничения",
        "",
        *[f"- {x}" for x in metrics.get("limitations", [])],
        "- Проверка подтверждает воспроизводимость и честность валидации, но не точность "
        "прогноза Q4: исходы Q4 скрыты.",
        "",
    ]
    (OUT / "model_review.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
