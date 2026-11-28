"""Build two defense charts from the T5 balance table and the T13 replay."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd


def taxi_chart(analytics, output):
    balance = (
        pd.read_parquet(analytics / "campaign_balance.parquet").set_index("category_id").loc[9]
    )
    fig, ax = plt.subplots(figsize=(8.4, 3.8), layout="constrained")
    labels = ["Назначен кешбэк", "Контроль без кешбэка"]
    shares = [100 * balance.active_share_treated, 100 * balance.active_share_control]
    bars = ax.barh(labels, shares, color=["#2349a6", "#7a879b"], height=0.53)
    ax.bar_label(bars, labels=[f"{value:.1f}%".replace(".", ",") for value in shares], padding=7)
    ax.invert_yaxis()
    ax.set(xlim=(0, 108), xlabel="Доля активных в такси в 2024 году, %")
    ax.set_title("Такси чаще назначали уже активным клиентам", loc="left", fontweight="bold")
    ax.text(
        0,
        -0.22,
        "Итог: в финальном снимке такси 1% не прошло проверку поддержки.",
        transform=ax.transAxes,
        color="#424d5b",
    )
    ax.spines[["top", "right", "left"]].set_visible(False)
    fig.savefig(output / "taxi_balance.png", dpi=160)
    plt.close(fig)


def travel_chart(analytics, output):
    scores = (
        pd.DataFrame(
            json.loads((analytics / "walk_forward.json").read_text(encoding="utf-8"))["policies"]
        )
        .set_index("policy")
        .loc[["gated", "robust"]]
    )
    point, low, high = (
        scores[column].to_numpy() / 1000
        for column in ("test_profit_rub", "test_low_rub", "test_high_rub")
    )
    fig, ax = plt.subplots(figsize=(8.4, 4.1), layout="constrained")
    for i, color in enumerate(("#b14839", "#2349a6")):
        ax.errorbar(
            point[i],
            i,
            xerr=[[point[i] - low[i]], [high[i] - point[i]]],
            fmt="o",
            color=color,
            capsize=5,
            linewidth=2,
        )
        ax.annotate(
            f"{point[i]:+.0f}",
            (point[i], i),
            xytext=(0, 13),
            textcoords="offset points",
            ha="center",
            color=color,
            fontweight="bold",
        )
    ax.axvline(0, linestyle="--", color="#7a879b", linewidth=1)
    ax.set_yticks(
        [0, 1],
        [
            "По точечной оценке\n2 предложения по путешествиям",
            "С проверкой устойчивости\n0 предложений по путешествиям",
        ],
    )
    ax.set(
        ylim=(1.5, -0.5),
        xlim=(-295, 142),
        xlabel="Оценка по августу–сентябрю, тыс. ₽ в пересчёте на квартал",
    )
    ax.set_title("Проверка устойчивости изменила состав политики", loc="left", fontweight="bold")
    ax.text(
        0,
        -0.25,
        "T13. 95% интервалы. Менялись и другие предложения.",
        transform=ax.transAxes,
        color="#424d5b",
    )
    ax.spines[["top", "right", "left"]].set_visible(False)
    fig.savefig(output / "travel_robustness.png", dpi=160)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--analytics", type=Path, default=Path("artifacts/analytics"))
    parser.add_argument("--output", type=Path, default=Path("presentation/charts"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    taxi_chart(args.analytics, args.output)
    travel_chart(args.analytics, args.output)


if __name__ == "__main__":
    main()
