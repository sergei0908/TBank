"""T5 (analyst): анализ исторических кампаний 2025-01…09 — эффект кешбэка.

Дизайн: назначения 2025 года случайны, поэтому эффект ставки r в категории c и месяце t
оценивается как разница средних между клиентами с назначением (treatment) и без назначения
(control) в той же ячейке (месяц, категория[, сегмент]). Для снижения шума используется
Z = spend_rub − organic_monthly_spend_rub (траты минус собственная база 2024).

Экономика на одного клиента-месяц с назначением (исторический факт, не прогноз):
    доход = m_c × uplift;  выплаты = фактический cashback_rub;  прибыль = доход − выплаты.

Вход: data/processed/panel.parquet (ML1), artifacts/segments.parquet (ML1).
Выход: artifacts/analytics/campaign_*.parquet, campaign_analysis.md, charts/campaign_*.png.
Запуск из корня: python notebooks/t5_campaign_analysis.py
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

YELLOW, GREY, DARK, RED, GREEN = "#FFDD2D", "#9AA0A6", "#333333", "#E5484D", "#43B581"
MIN_TREATED = 30  # ниже — «мало наблюдений»
plt.rcParams.update({"figure.dpi": 120, "axes.spines.top": False, "axes.spines.right": False})


def load(processed: Path, artifacts: Path, raw: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    cols = [
        "user_id",
        "month",
        "category_id",
        "spend_rub",
        "cashback_rub",
        "rate_pct",
        "is_treated",
        "m_c",
        "eligible",
        "is_training_eligible",
        "organic_monthly_spend_rub",
    ]
    panel = pd.read_parquet(processed / "panel.parquet", columns=cols)
    data = panel[
        panel["month"].ge("2025-01") & panel["eligible"] & panel["is_training_eligible"]
    ].copy()
    seg = pd.read_parquet(artifacts / "segments.parquet", columns=["user_id", "segment_id"])
    data = data.merge(seg, on="user_id", how="left", validate="many_to_one")
    data["z"] = data["spend_rub"] - data["organic_monthly_spend_rub"]
    # Слой: был ли клиент активен в категории в 2024. В части категорий назначения
    # получали в основном активные клиенты, поэтому сравнение ведётся внутри слоя.
    data["is_active_2024"] = data["organic_monthly_spend_rub"].gt(0)
    cats = pd.read_csv(raw / "categories.csv", sep=";")[["category_id", "name", "m_c"]]
    return data, cats


def cell_effects(data: pd.DataFrame, extra: list[str]) -> pd.DataFrame:
    """Эффект в ячейке (месяц, категория, слой активности, *extra, ставка) против контроля."""
    keys = ["month", "category_id", "is_active_2024", *extra]
    ctrl = (
        data[~data["is_treated"]]
        .groupby(keys)
        .agg(
            c_mean=("spend_rub", "mean"),
            c_z=("z", "mean"),
            c_var=("z", "var"),
            c_n=("z", "size"),
        )
    )
    treat = (
        data[data["is_treated"]]
        .groupby([*keys, "rate_pct"])
        .agg(
            t_mean=("spend_rub", "mean"),
            t_z=("z", "mean"),
            t_var=("z", "var"),
            t_n=("z", "size"),
            cb=("cashback_rub", "mean"),
            cb_var=("cashback_rub", "var"),
            m_c=("m_c", "first"),
        )
        .join(ctrl, on=keys)
        .dropna(subset=["c_z"])
        .reset_index()
    )
    treat["uplift"] = treat["t_z"] - treat["c_z"]
    treat["uplift_var"] = treat["t_var"].fillna(0) / treat["t_n"] + treat["c_var"].fillna(
        0
    ) / treat["c_n"].clip(lower=1)
    treat["profit"] = treat["m_c"] * treat["uplift"] - treat["cb"]
    treat["profit_var"] = (
        treat["m_c"] ** 2 * treat["uplift_var"] + treat["cb_var"].fillna(0) / treat["t_n"]
    )
    return treat


def summarize(cells: pd.DataFrame, by: list[str]) -> pd.DataFrame:
    """Средневзвешенно по числу клиентов с назначением; SE — из дисперсий ячеек."""

    def one(g: pd.DataFrame) -> pd.Series:
        w = g["t_n"].to_numpy(dtype=float)
        tot = w.sum()

        def avg(col: str) -> float:
            return float(np.dot(g[col], w) / tot)

        def se(col: str) -> float:
            return float(np.sqrt(np.dot(g[col], w**2)) / tot)

        control = avg("c_mean")
        uplift = avg("uplift")
        return pd.Series(
            {
                "n_treated": int(tot),
                "n_control": int(g["c_n"].sum()),
                "control_spend_rub": control,
                "uplift_rub": uplift,
                "uplift_se_rub": se("uplift_var"),
                "uplift_pct": uplift / control * 100 if control else np.nan,
                "cashback_rub": avg("cb"),
                "incremental_revenue_rub": float(np.dot(g["m_c"] * g["uplift"], w) / tot),
                "profit_rub": avg("profit"),
                "profit_se_rub": se("profit_var"),
            }
        )

    out = cells.groupby(by).apply(one, include_groups=False).reset_index()
    out["n_treated"] = out["n_treated"].astype(int)
    out["n_control"] = out["n_control"].astype(int)
    out["profit_ci_low_rub"] = out["profit_rub"] - 1.96 * out["profit_se_rub"]
    out["profit_ci_high_rub"] = out["profit_rub"] + 1.96 * out["profit_se_rub"]
    out["is_supported"] = out["n_treated"] >= MIN_TREATED
    out["profit_significant"] = (out["profit_ci_low_rub"] > 0) | (out["profit_ci_high_rub"] < 0)
    return out


def _smd(frame: pd.DataFrame) -> pd.Series:
    g = frame.groupby(["category_id", "is_treated"])["organic_monthly_spend_rub"]
    b = g.agg(["mean", "std"]).unstack("is_treated")
    pooled = np.sqrt((b[("std", True)] ** 2 + b[("std", False)] ** 2) / 2)
    return (b[("mean", True)] - b[("mean", False)]) / pooled


def balance(data: pd.DataFrame) -> pd.DataFrame:
    """Баланс групп по базе 2024: по всей категории и внутри слоя активных клиентов."""
    share = data.groupby(["category_id", "is_treated"])["is_active_2024"].mean().unstack()
    out = pd.DataFrame(
        {
            "active_share_treated": share[True],
            "active_share_control": share[False],
            "n_treated": data[data["is_treated"]].groupby("category_id").size(),
            "std_mean_diff_raw": _smd(data),
            "std_mean_diff_active": _smd(data[data["is_active_2024"]]),
        }
    )
    out["is_targeted"] = (out["active_share_treated"] - out["active_share_control"]) > 0.2
    return out.reset_index()


def interactions(data: pd.DataFrame) -> pd.DataFrame:
    """Эффект в зависимости от числа одновременных назначений у клиента в месяце."""
    n_off = (
        data[data["is_treated"]].groupby(["user_id", "month"]).size().rename("n_offers_in_month")
    )
    treated = data[data["is_treated"]].join(n_off, on=["user_id", "month"])
    keys = ["month", "category_id", "is_active_2024"]
    ctrl = data[~data["is_treated"]].groupby(keys)["z"].mean().rename("c_z")
    treated = treated.join(ctrl, on=keys)
    treated["uplift"] = treated["z"] - treated["c_z"]
    return (
        treated.groupby("n_offers_in_month")
        .agg(
            n=("uplift", "size"),
            uplift_rub=("uplift", "mean"),
            cashback_rub=("cashback_rub", "mean"),
        )
        .reset_index()
    )


# ----------------------------------------------------------------------------- charts


def _save(fig, path: Path) -> str:
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return path.name


def charts(rate: pd.DataFrame, cat_rate: pd.DataFrame, cats: pd.DataFrame, out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    files = []
    fig, ax = plt.subplots(figsize=(7, 3.8))
    ax.bar(rate["rate_pct"].astype(str), rate["uplift_pct"], color=YELLOW, edgecolor=DARK)
    ax.errorbar(
        rate["rate_pct"].astype(str),
        rate["uplift_pct"],
        yerr=1.96 * rate["uplift_se_rub"] / rate["control_spend_rub"] * 100,
        fmt="none",
        ecolor=DARK,
        capsize=4,
    )
    for i, v in enumerate(rate["uplift_pct"]):
        ax.text(i, v, f"+{v:.0f}%", ha="center", va="bottom", fontsize=9)
    ax.set_xlabel("Ставка кешбэка, %")
    ax.set_ylabel("Прирост трат к контролю, %")
    ax.set_title("Эффект кешбэка на траты в категории (2025, факт)")
    files.append(_save(fig, out / "campaign_uplift_by_rate.png"))

    fig, ax = plt.subplots(figsize=(7, 3.8))
    x = np.arange(len(rate))
    ax.bar(
        x - 0.2, rate["incremental_revenue_rub"], 0.4, label="Доход банка с прироста", color=GREEN
    )
    ax.bar(x + 0.2, rate["cashback_rub"], 0.4, label="Выплаченный кешбэк", color=RED)
    ax.plot(x, rate["profit_rub"], "o-", color=DARK, label="Прибыль")
    ax.axhline(0, color=DARK, lw=0.8)
    ax.set_xticks(x, rate["rate_pct"].astype(str))
    ax.set_xlabel("Ставка кешбэка, %")
    ax.set_ylabel("₽ на клиента в месяц")
    ax.set_title("Экономика акции: доход vs выплаты (2025, факт)")
    ax.legend(fontsize=8)
    files.append(_save(fig, out / "campaign_economics_by_rate.png"))

    names = cats.set_index("category_id")["name"]
    piv = cat_rate.pivot(index="category_id", columns="rate_pct", values="profit_rub")
    piv.index = [names.get(i, i) for i in piv.index]
    lim = np.nanpercentile(np.abs(piv.to_numpy()), 95)
    fig, ax = plt.subplots(figsize=(8, 7))
    im = ax.imshow(piv.to_numpy(), cmap="RdYlGn", vmin=-lim, vmax=lim, aspect="auto")
    ax.set_xticks(range(piv.shape[1]), [f"{c}%" for c in piv.columns])
    ax.set_yticks(range(piv.shape[0]), piv.index, fontsize=8)
    for (i, j), v in np.ndenumerate(piv.to_numpy()):
        if not np.isnan(v):
            ax.text(j, i, f"{v:.0f}", ha="center", va="center", fontsize=7)
    ax.set_title("Прибыль банка, ₽ на клиента-месяц: категория × ставка (2025, факт)")
    fig.colorbar(im, ax=ax, shrink=0.6, label="₽")
    files.append(_save(fig, out / "campaign_profit_category_rate.png"))
    return files


# ----------------------------------------------------------------------------- report


def fmt(x: float, d: int = 0) -> str:
    return f"{x:,.{d}f}".replace(",", " ")


def report(data, rate, cat_rate, seg_rate, bal, inter, cats, files) -> str:
    names = cats.set_index("category_id")["name"]
    rate_rows = "\n".join(
        f"| {int(r.rate_pct)}% | {fmt(r.n_treated)} | {fmt(r.control_spend_rub)} | "
        f"+{fmt(r.uplift_rub)} ± {fmt(1.96 * r.uplift_se_rub)} | +{r.uplift_pct:.0f}% | "
        f"{fmt(r.incremental_revenue_rub, 1)} | {fmt(r.cashback_rub, 1)} | **{fmt(r.profit_rub, 1)}** |"
        for r in rate.itertuples()
    )
    pos = cat_rate[cat_rate["profit_rub"] > 0].sort_values("profit_rub", ascending=False)
    pos_rows = "\n".join(
        f"| {names.get(r.category_id, r.category_id)} | {int(r.rate_pct)}% | {fmt(r.n_treated)} | "
        f"{r.uplift_pct:+.0f}% | {fmt(r.profit_rub, 1)} | [{fmt(r.profit_ci_low_rub, 1)}; "
        f"{fmt(r.profit_ci_high_rub, 1)}] | {'да' if r.profit_significant else 'нет'} |"
        for r in pos.itertuples()
    )
    seg1 = seg_rate[seg_rate["rate_pct"] == 1]
    seg_rows = "\n".join(
        f"| {int(r.segment_id)} | {fmt(r.n_treated)} | {r.uplift_pct:+.0f}% | {fmt(r.profit_rub, 1)} |"
        for r in seg1.itertuples()
    )
    targeted = bal[bal["is_targeted"]]
    tgt_rows = "\n".join(
        f"| {names.get(r.category_id)} | {r.active_share_treated:.0%} | {r.active_share_control:.0%} | "
        f"{r.std_mean_diff_raw:+.2f} | {r.std_mean_diff_active:+.2f} |"
        for r in targeted.itertuples()
    )
    other = bal[~bal["is_targeted"]]
    max_other = other["std_mean_diff_raw"].abs().max()
    weak = cat_rate[~cat_rate["is_supported"]]
    inter_rows = ", ".join(
        f"{int(r.n_offers_in_month)} акц.: +{fmt(r.uplift_rub)} ₽ (n={fmt(r.n)})"
        for r in inter.itertuples()
    )
    n_sig_pos = int((cat_rate["profit_significant"] & (cat_rate["profit_rub"] > 0)).sum())
    return f"""# Анализ кампаний 2025 (T5)

Владелец: Analyst. Скрипт: `notebooks/t5_campaign_analysis.py`. Данные: `data/processed/panel.parquet`
(ML1), сегменты `artifacts/segments.parquet` (ML1). Период: 2025-01…2025-09.
**Это исторические факты, не прогноз на Q4.**

## Метод

- Эффект = траты клиентов с назначением минус траты клиентов без назначения **в том же месяце,
  категории и слое активности 2024** (а не сравнение с 2024 — так убирается сезонность и отбор).
- Для снижения шума сравниваются Z = траты − собственная база клиента 2024.
- Экономика на клиента-месяц с назначением: доход = m_c × uplift; выплаты = фактический
  `cashback_rub`; прибыль = доход − выплаты (полная стоимость кешбэка, без коэффициента 0,7).
- Наблюдений: {fmt(len(data))} клиент-месяц-категорий, из них с назначением {fmt(int(data["is_treated"].sum()))}.
- 95% интервалы: ±1,96 SE из дисперсий ячеек (без учёта повторов клиента — интервалы занижены).

## 1. Баланс групп

В {len(other)} категориях группы сбалансированы: |стандартизованная разница базы 2024| ≤ {max_other:.2f}.
В {len(targeted)} категориях назначения **получали в основном клиенты, уже активные в категории** —
простое сравнение treatment/control там завышало бы эффект:

| Категория | Активны в 2024: акция | Активны в 2024: контроль | SMD по всей базе | SMD внутри активных |
|---|---|---|---|---|
{tgt_rows}

Поэтому эффект везде оценивается **внутри слоя** «активен / не активен в категории в 2024»
(месяц × категория × слой). Внутри слоя активных разница баз заметно меньше.

## 2. Эффект и экономика по ставкам (все категории)

| Ставка | Назначений | Траты контроля, ₽/мес | Uplift, ₽ (95% ДИ) | Uplift, % | Доход банка, ₽ | Кешбэк, ₽ | Прибыль, ₽ |
|---|---|---|---|---|---|---|---|
{rate_rows}

**Вывод:** кешбэк сильно увеличивает траты (+{rate["uplift_pct"].iloc[0]:.0f}% при 1%, +{rate["uplift_pct"].iloc[-1]:.0f}% при {int(rate["rate_pct"].iloc[-1])}%),
но **в среднем на любой ставке банк теряет деньги**: кешбэк платится со всего оборота в
категории, а доход банк получает только с прироста при марже m_c = 0,6–4,5%.
Порог окупаемости: прирост/база > p / (m_c − p) — при p = 1% и m_c = 4% нужно > +33%.

![uplift](charts/{files[0]})
![economics](charts/{files[1]})

## 3. Где акция окупается: категория × ставка

Положительная прибыль только в {len(pos)} из {len(cat_rate)} комбинаций, все — ставки 1–2% в
категориях с высокой маржой. Статистически значимо положительных: {n_sig_pos}.

| Категория | Ставка | Назначений | Uplift, % | Прибыль, ₽/клиент-мес | 95% ДИ | Значимо |
|---|---|---|---|---|---|---|
{pos_rows}

![profit](charts/{files[2]})

## 4. Сегменты ML1 (ставка 1%)

| Сегмент | Назначений | Uplift, % | Прибыль, ₽/клиент-мес |
|---|---|---|---|
{seg_rows}

Сегмент 0 (без истории) — {fmt(int(seg_rate[seg_rate["segment_id"] == 0]["n_treated"].sum()))} назначений, оценки ненадёжны.

## 5. Поддержка и взаимодействия

- Комбинаций категория × ставка с < {MIN_TREATED} назначениями: {len(weak)} (см. `campaign_effect_category_rate.parquet`, `is_supported`).
- Одновременные назначения у клиента в месяце: {inter_rows}. Существенной разницы эффекта
  нет → допущение аддитивности эффектов в MVP приемлемо.

## Что это значит для решения

1. Оптимизатор должен выбирать преимущественно **1–2%** и только в высокомаржинальных
   категориях; «не предлагать» — законный и частый выбор.
2. Большие ставки (5–10%) дают наибольший прирост оборота, но наибольший убыток.
3. Положительные оценки малы, и ни одна не значима на уровне 95% → нужна осторожная политика (shrinkage,
   штраф за неопределённость), бюджет не обязан исчерпываться.

## Ограничения

- Интервалы не учитывают повторные наблюдения одного клиента (кластеризацию) — реальная
  неопределённость больше.
- Эффект измерен в месяце акции; перенос трат между месяцами и категориями не оценивался.
- Анкетные признаки не использовались; сегменты — ML1 по поведению 2024.
"""


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--processed", type=Path, default=Path("data/processed"))
    p.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    p.add_argument("--raw", type=Path, default=Path("hackathon_cashback"))
    a = p.parse_args()
    out = a.artifacts / "analytics"
    data, cats = load(a.processed, a.artifacts, a.raw)

    base_cells = cell_effects(data, [])
    rate = summarize(base_cells, ["rate_pct"])
    cat_rate = summarize(base_cells, ["category_id", "rate_pct"])
    seg_rate = summarize(cell_effects(data, ["segment_id"]), ["segment_id", "rate_pct"])
    bal = balance(data)
    inter = interactions(data)

    out.mkdir(parents=True, exist_ok=True)
    for name, frame in (
        ("campaign_effect_rate", rate),
        ("campaign_effect_category_rate", cat_rate),
        ("campaign_effect_segment_rate", seg_rate),
        ("campaign_balance", bal),
    ):
        frame.to_parquet(out / f"{name}.parquet", index=False)
    files = charts(rate, cat_rate, cats, out / "charts")
    text = report(data, rate, cat_rate, seg_rate, bal, inter, cats, files)
    (out / "campaign_analysis.md").write_text(text, encoding="utf-8")
    summary = {
        "period": "2025-01..2025-09",
        "n_observations": int(len(data)),
        "n_treated": int(data["is_treated"].sum()),
        "profit_positive_cells": int((cat_rate["profit_rub"] > 0).sum()),
        "profit_positive_significant_cells": int(
            (cat_rate["profit_significant"] & (cat_rate["profit_rub"] > 0)).sum()
        ),
        "by_rate": rate[["rate_pct", "uplift_pct", "profit_rub"]].round(2).to_dict("records"),
    }
    (out / "campaign_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"saved: {out}/campaign_analysis.md, 4 parquet, {len(files)} charts")


if __name__ == "__main__":
    main()
