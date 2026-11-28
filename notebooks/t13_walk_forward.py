"""T13. Walk-forward: решение принимается только по январю–июлю 2025, проверяется на августе–сентябре.

Политики (сегменты ML1 зафиксированы, правила кейса соблюдены: ≤ 3 категории на сегмент,
одна ставка на категорию, ставка ≤ r_max, номинал ≤ бюджета):
  A. «Ворота по истории» — метод команды: эффект внутри слоя активности 2024 с вычетом
     собственной базы (CUPED-подобно), выбор по прибыли > 0;
  B. «Наивный uplift» — тот же отбор, но эффект = траты получателей − траты контроля без
     поправки на активность и базу (типичная ошибка, которую нашли в T5);
  C. «Популярные категории» — топ-3 категории сегмента по тратам 2024, ставка 1%;
  D. Финальный снимок BE (решение ML2 обучено на всей истории — для справки).
Оценка всех политик — метод T12 только на кампаниях августа–сентября, бутстрэп по клиентам.

Запуск из корня репозитория:
    python notebooks/t13_walk_forward.py --snapshot <финальный снимок decision-...>
Выход: artifacts/analytics/walk_forward.md, walk_forward.json, walk_forward.parquet,
charts/walk_forward.png
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import t8_economics_validation as t8  # noqa: E402
import t12_strategy_gate as t12  # noqa: E402

TRAIN = ("2025-01", "2025-07")
TEST = ("2025-08", "2025-09")
MIN_SUPPORT_ROWS = 30
MIN_PROB = 0.9  # устойчивый отбор: P(прибыль > 0) по бутстрэпу на обучающем периоде
NAMES = {
    "robust": "A. Ворота по истории, устойчивый отбор (P > 0 ≥ 90%)",
    "gated": "A0. Ворота по истории, точечная оценка",
    "naive_uplift": "B. Наивный uplift без поправки",
    "popular": "C. Популярные категории, 1%",
    "final": "D. Финальный снимок BE (справочно)",
}


def fmt(x: float, d: int = 0) -> str:
    return t12.fmt(x, d)


def raw_effects(panel_treated: pd.DataFrame, processed: Path, cats: pd.DataFrame) -> pd.DataFrame:
    """Наивный эффект: траты получателя − средние траты контроля в месяце и категории."""
    p = pd.read_parquet(processed / "panel.parquet", columns=t12.PANEL_COLS)
    d = p[p["month"].ge("2025-01") & p["eligible"] & p["is_training_eligible"]]
    ctrl = d[~d["is_treated"]].groupby(["month", "category_id"])["spend_rub"].mean().rename("cs")
    t = panel_treated.join(ctrl, on=["month", "category_id"])
    t = t.assign(
        v=t["category_id"].map(cats["m_c"]) * (t["spend_rub"] - t["cs"]) - t["cashback_rub"]
    )
    return t


def candidates(
    treated: pd.DataFrame,
    segments: pd.DataFrame,
    activity: pd.DataFrame,
    base: pd.DataFrame,
    cats: pd.DataFrame,
    layered: bool,
    boot: t12.Bootstrap | None = None,
) -> pd.DataFrame:
    """Прогноз прибыли на квартал для всех сегмент × категория × ставка по обучающему периоду."""
    seg_of = treated.merge(segments, on="user_id", how="left")
    sizes = segments.groupby("segment_id")["user_id"].nunique()
    base_seg = base.merge(segments, on="user_id").groupby(["segment_id", "category_id"])["s0"].sum()
    rows = []
    for (cat, rate), pool in seg_of.groupby(["category_id", "rate_pct"]):
        if not cats.loc[cat, "eligible"] or rate > cats.loc[cat, "r_max_pct"]:
            continue
        act = activity[activity["category_id"] == cat].set_index("user_id")["active"]
        for seg_id, n in sizes.items():
            if seg_id == 0:  # без истории — не назначаем (как у ML2: cold start без заимствования)
                continue
            own = pool[pool["segment_id"] == seg_id]
            data = own if len(own) >= MIN_SUPPORT_ROWS else pool
            members = segments.loc[segments["segment_id"] == seg_id, "user_id"]
            if layered:
                a_rows, i_rows = data[data["active"]], data[~data["active"]]
                if len(a_rows) < MIN_SUPPORT_ROWS:
                    continue
                w_a = float(act.reindex(members).fillna(False).mean())
                p_i = i_rows["v"].mean() if len(i_rows) >= t12.MIN_LAYER_ROWS else 0.0
                per_cm = w_a * a_rows["v"].mean() + (1 - w_a) * p_i
                prob = np.nan
                if boot is not None:
                    _, d_a, _ = boot.layer(a_rows)
                    _, d_i, _ = boot.layer(i_rows)
                    d_i = np.zeros_like(d_a) if np.isnan(d_i).all() else np.nan_to_num(d_i, nan=p_i)
                    draws = w_a * np.nan_to_num(d_a, nan=per_cm) + (1 - w_a) * d_i
                    prob = float((draws > 0).mean())
            else:
                if len(data) < MIN_SUPPORT_ROWS:
                    continue
                per_cm = data["v"].mean()
                prob = np.nan
            rows.append(
                {
                    "segment_id": int(seg_id),
                    "category_id": int(cat),
                    "category_name": cats.loc[cat, "name"],
                    "rate_pct": int(rate),
                    "n_clients": int(n),
                    "incremental_profit_rub": float(per_cm * 3 * n),
                    "nominal_cost_rub": float(base_seg.get((seg_id, cat), 0.0) * rate / 100 * 3),
                    "train_prob_positive": prob,
                }
            )
    return pd.DataFrame(rows)


def optimize(cand: pd.DataFrame, budget: float) -> pd.DataFrame:
    """Лучшая ставка в категории → топ-3 категории сегмента по прибыли > 0 → лимит бюджета."""
    pos = cand[cand["incremental_profit_rub"] > 0]
    best = pos.sort_values("incremental_profit_rub", ascending=False).drop_duplicates(
        ["segment_id", "category_id"]
    )
    top = best.groupby("segment_id", group_keys=False).head(3)
    top = top.sort_values("incremental_profit_rub", ascending=False)
    keep = top["nominal_cost_rub"].cumsum() <= budget
    return top[keep].reset_index(drop=True)


def popular(segments: pd.DataFrame, base: pd.DataFrame, cats: pd.DataFrame) -> pd.DataFrame:
    eligible = cats.index[cats["eligible"] == 1]
    b = base[base["category_id"].isin(eligible)].merge(segments, on="user_id")
    b = b[b["segment_id"] != 0]
    agg = b.groupby(["segment_id", "category_id"])["s0"].sum().reset_index()
    top = agg.sort_values("s0", ascending=False).groupby("segment_id").head(3)
    sizes = segments.groupby("segment_id")["user_id"].nunique()
    return pd.DataFrame(
        {
            "segment_id": top["segment_id"].astype(int),
            "category_id": top["category_id"].astype(int),
            "category_name": top["category_id"].map(cats["name"]),
            "rate_pct": 1,
            "n_clients": top["segment_id"].map(sizes).astype(int),
            "incremental_profit_rub": 0.0,
            "nominal_cost_rub": top["s0"] * 0.01 * 3,
        }
    ).reset_index(drop=True)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--data", type=Path, default=Path("hackathon_cashback"))
    p.add_argument("--processed", type=Path, default=Path("data/processed"))
    p.add_argument("--out", type=Path, default=Path("artifacts/analytics"))
    a = p.parse_args()

    cats_raw = pd.read_csv(a.data / "categories.csv", sep=";")
    cats = cats_raw.set_index("category_id")
    treated, activity = t12.load_history(a.processed, cats)
    raw = raw_effects(treated.drop(columns="v"), a.processed, cats)
    base, budget, _ = t8.validator_base(a.data)
    segments = pd.read_parquet(a.snapshot / "segments.parquet")[["user_id", "segment_id"]]
    boot = t12.Bootstrap(np.sort(treated["user_id"].unique()))

    train = treated["month"].between(*TRAIN)
    test = treated[treated["month"].between(*TEST)]

    gated_cand = candidates(treated[train], segments, activity, base, cats, True, boot)
    policies = {
        "robust": optimize(gated_cand[gated_cand["train_prob_positive"] >= MIN_PROB], budget),
        "gated": optimize(gated_cand, budget),
        "naive_uplift": optimize(
            candidates(raw[raw["month"].between(*TRAIN)], segments, activity, base, cats, False),
            budget,
        ),
        "popular": popular(segments, base, cats),
    }
    recs = pd.read_parquet(a.snapshot / "recommendations.parquet")
    policies["final"] = recs[recs["is_selected"].astype(bool)][
        [
            "segment_id",
            "category_id",
            "category_name",
            "rate_pct",
            "n_clients",
            "incremental_profit_rub",
            "nominal_cost_rub",
        ]
    ]

    offers, summary = [], []
    for key, pol in policies.items():
        g, total = t12.score_offers(pol, test, segments, activity, boot)
        g.insert(0, "policy", key)
        offers.append(g)
        low, high = np.percentile(total, [2.5, 97.5])
        summary.append(
            {
                "policy": key,
                "name": NAMES[key],
                "n_offers": len(pol),
                "nominal_cost_rub": float(pol["nominal_cost_rub"].sum()),
                "train_forecast_rub": float(pol["incremental_profit_rub"].sum()),
                "test_profit_rub": float(g["hist_profit_rub"].fillna(0).sum()),
                "test_low_rub": float(low),
                "test_high_rub": float(high),
                "prob_positive": float((total > 0).mean()),
                "n_no_history": int((g["verdict"] == "нет истории").sum()),
                "offers": "; ".join(
                    f"С{r.segment_id} {r.category_name} {r.rate_pct}%" for r in pol.itertuples()
                ),
            }
        )
    offers = pd.concat(offers, ignore_index=True)
    summary = pd.DataFrame(summary)

    a.out.mkdir(parents=True, exist_ok=True)
    offers.to_parquet(a.out / "walk_forward.parquet", index=False)
    (a.out / "walk_forward.json").write_text(
        json.dumps(
            {
                "train": TRAIN,
                "test": TEST,
                "budget_rub": budget,
                "policies": json.loads(summary.to_json(orient="records", force_ascii=False)),
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    fig, ax = plt.subplots(figsize=(9, 3.8))
    x = np.arange(len(summary))
    colors = ["#FFDD2D", "#F2C94C", "#9AA0A6", "#E5484D", "#2F80ED"]
    err = np.vstack(
        [
            summary["test_profit_rub"] - summary["test_low_rub"],
            summary["test_high_rub"] - summary["test_profit_rub"],
        ]
    )
    ax.bar(x, summary["test_profit_rub"] / 1e3, yerr=err / 1e3, capsize=5, color=colors)
    ax.axhline(0, color="#333", lw=0.8)
    short = {
        "robust": "A. Ворота,\nустойчивый отбор",
        "gated": "A0. Ворота,\nточечная оценка",
        "naive_uplift": "B. Наивный uplift\nбез поправки",
        "popular": "C. Популярные\nкатегории, 1%",
        "final": "D. Финальный снимок\n(справочно)",
    }
    for i, v in enumerate(summary["test_profit_rub"]):
        ax.text(
            i + 0.22,
            8 if v >= 0 else -8,
            f"{v / 1e3:+.0f}",
            ha="center",
            va="bottom" if v >= 0 else "top",
            fontsize=9,
        )
    ax.set_xticks(x, [short[k] for k in summary["policy"]], fontsize=8)
    ax.set_ylabel("Прибыль на авг–сен 2025,\nтыс. ₽ за квартал")
    ax.set_title("Решение по январю–июлю, проверка на августе–сентябре", fontsize=10)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(a.out / "charts" / "walk_forward.png", dpi=130)
    plt.close(fig)

    lines = [
        "# Walk-forward проверка стратегии (T13)",
        "",
        "Скрипт: `notebooks/t13_walk_forward.py`. Решение строится только по кампаниям "
        f"{TRAIN[0]}…{TRAIN[1]}, проверка — по кампаниям {TEST[0]}…{TEST[1]} (метод T12, "
        f"бутстрэп по клиентам). Суммы — ₽ за квартал. Бюджет {fmt(budget)} ₽, сегменты ML1 "
        "из финального снимка, ≤ 3 категории на сегмент.",
        "",
        "| Политика | Предл. | Номинал, ₽ | Прогноз по янв–июл, ₽ | Факт авг–сен, ₽ | 95% ДИ, ₽ "
        "| P(> 0) | Без истории в авг–сен |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in summary.itertuples():
        forecast = fmt(r.train_forecast_rub) if r.policy != "popular" else "—"
        lines.append(
            f"| {r.name} | {r.n_offers} | {fmt(r.nominal_cost_rub)} | {forecast} | "
            f"{fmt(r.test_profit_rub)} | {fmt(r.test_low_rub)} … {fmt(r.test_high_rub)} | "
            f"{r.prob_positive:.0%} | {r.n_no_history} |"
        )
    lines += ["", "![Walk-forward](charts/walk_forward.png)", "", "## Состав политик", ""]
    for r in summary.itertuples():
        lines.append(f"- **{r.name}:** {r.offers or 'нет предложений'}")
    lines += ["", "## Предложения на августе–сентябре", ""]
    for key, g in offers.groupby("policy", sort=False):
        lines += [f"### {NAMES[key]}", "", *t12.offer_table(g), ""]
    lines += [
        "## Как читать",
        "",
        "- Политики A, B, C не видели август–сентябрь: это честная проверка «предсказали → "
        "сбылось ли». Политика D обучена ML2 на всей истории до сентября — только для справки.",
        f"- Правило устойчивого отбора (A) задано до проверки: предложение берётся, только если "
        f"по бутстрэпу клиентов на январе–июле P(прибыль > 0) ≥ {MIN_PROB:.0%}. A0 — тот же "
        "метод по точечной оценке: он берёт путешествия, где прибыль января–июля держится на "
        "5 клиентах с крупными покупками (тяжёлый хвост, см. T3).",
        "- Сравнение A и B показывает цену ошибки таргетинга: без поправки на активность "
        "и базу клиента отбор тянется к категориям, где кешбэк получали уже активные клиенты.",
        "- Интервалы широкие: на два месяца приходится 21–32 назначения на предложение.",
        "",
    ]
    (a.out / "walk_forward.md").write_text("\n".join(lines), encoding="utf-8")
    print(summary.drop(columns=["offers", "name"]).round(0).to_string())
    for r in summary.itertuples():
        print(r.policy, "|", r.offers)


if __name__ == "__main__":
    main()
