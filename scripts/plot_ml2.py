"""Create a report for the analyst and PM from a completed ML2 run."""

import argparse
import json
from pathlib import Path

import matplotlib
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

MODEL_NAMES = {
    "seasonal_naive": "Seasonal Naive",
    "statistical_uplift": "Statistical Uplift",
    "catboost_s_learner": "CatBoost S-Learner",
}


def plot_report(artifacts, output):
    report = json.loads((artifacts / "model_metrics.json").read_text(encoding="utf-8"))
    quarter = pd.read_parquet(artifacts / "predictions.parquet").query("rate_pct > 0")
    evidence = pd.read_parquet(artifacts / "treatment_support.parquet")
    output.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(2, 2, figsize=(12, 8), layout="constrained")
    holdout = pd.DataFrame(report["models"]).set_index("model_name").rename(index=MODEL_NAMES)
    for ax, column, title in [
        (axes[0, 0], "mae_rub", "Ошибка прогноза расходов"),
        (axes[0, 1], "uplift_calibration_error_rub", "Ошибка калибровки эффекта"),
    ]:
        holdout[column].plot.barh(ax=ax, color="#18656c")
        ax.set(title=f"{title} • август–сентябрь", xlabel="₽ / клиент-месяц", ylabel="")
    support = quarter.groupby("rate_pct").is_supported.agg(["sum", "size"])
    support["unavailable"] = support["size"] - support["sum"]
    support[["sum", "unavailable"]].rename(
        columns={"sum": "Есть поддержка", "unavailable": "Недостаточно поддержки"}
    ).plot.bar(ax=axes[1, 0], stacked=True, color=["#18656c", "#d8e1df"], rot=0)
    axes[1, 0].set(
        title="Историческая поддержка по ставкам", xlabel="Ставка, %", ylabel="Сегменты × категории"
    )
    comparison = report["holdout"]["policies"]["vs_no_cashback"]
    labels = {**MODEL_NAMES, "popularity_policy": "Популярные категории"}
    coverage = pd.Series(
        {
            labels[key]: 100 * item["coverage"]
            for key, item in comparison.items()
            if item["intended_union_hist_rows"]
        }
    )
    if len(coverage):
        coverage.plot.barh(ax=axes[1, 1], color="#c78638")
    axes[1, 1].set(
        title="Покрытие оценки политик • август–сентябрь", xlabel="% целевых строк", xlim=(0, 100)
    )
    fig.savefig(output / "model_comparison.png", dpi=160)
    plt.close(fig)

    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 4.8), layout="constrained")
    for rate, values in quarter.loc[quarter.is_supported].groupby("rate_pct"):
        left.scatter(
            [rate] * len(values),
            values.uplift_rub / (3 * values.n_clients),
            color="#18656c",
            alpha=0.65,
        )
    left.axhline(0, color="#293334", linewidth=0.8)
    left.set(
        title="Реакция на ставку • поддержанные сценарии",
        xlabel="Ставка, %",
        ylabel="Прогноз uplift, ₽ / клиент-месяц",
        xticks=sorted(quarter.rate_pct.unique()),
    )
    taxi = evidence.query("category_id == 9 and rate_pct == 1 and activity_2024").copy()
    if not taxi.empty:
        taxi.index = [
            f"Сегмент {segment}\nНазначений в сравнении: {count}"
            for segment, count in zip(taxi.segment_id, taxi.n_treated_observations, strict=True)
        ]
        taxi[["raw_contrast", "unit_contrast"]].rename(
            columns={
                "raw_contrast": "Разность расходов",
                "unit_contrast": "После вычета базы 2024",
            }
        ).plot.bar(ax=right, color=["#c78638", "#18656c"], rot=0)
        right.margins(y=0.22)
    right.axhline(0, color="#293334", linewidth=0.8)
    right.set(
        title="Такси 1% • исторические сравнения активных клиентов",
        xlabel="",
        ylabel="Разность, ₽ / клиент-месяц",
    )
    fig.savefig(output / "rate_response_and_taxi.png", dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    parser.add_argument("--output", type=Path, default=Path("artifacts/runs/ml2_report"))
    args = parser.parse_args()
    plot_report(args.artifacts, args.output)
