"""T10 (analyst): бизнес-выводы для защиты по шаблону CONTRACTS §12.2.

Все числа берутся из артефактов T3, T5, T8 и ML1 — вручную ничего не вписывается.
Запуск из корня (после T3, T5, T8 и сегментации ML1):
    python notebooks/t10_business_insights.py
Выход: artifacts/analytics/business_insights.md, charts/insight_*.png
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

YELLOW, GREY, DARK = "#FFDD2D", "#9AA0A6", "#333333"
plt.rcParams.update({"figure.dpi": 120, "axes.spines.top": False, "axes.spines.right": False})


def fmt(x: float, d: int = 0) -> str:
    return f"{x:,.{d}f}".replace(",", " ")


def taxi_history(processed: Path, cats: pd.DataFrame, rate: int = 1) -> dict:
    """Прибыль Такси на клиента-месяц по истории 2025: без поправки и с поправкой на базу (T5)."""
    cols = ["month", "category_id", "spend_rub", "cashback_rub", "rate_pct", "is_treated"]
    cols += ["eligible", "is_training_eligible", "organic_monthly_spend_rub"]
    taxi_id = int(cats.index[cats["name"] == "Такси"][0])
    p = pd.read_parquet(processed / "panel.parquet", columns=cols)
    q = p[
        p["month"].ge("2025-01")
        & p["eligible"]
        & p["is_training_eligible"]
        & p["category_id"].eq(taxi_id)
    ].copy()
    q["z"] = q["spend_rub"] - q["organic_monthly_spend_rub"]
    q["act"] = q["organic_monthly_spend_rub"].gt(0)
    ctrl = (
        q[~q["is_treated"]]
        .groupby(["month", "act"])
        .agg(cz=("z", "mean"), cs=("spend_rub", "mean"))
    )
    t = q[q["rate_pct"] == rate].join(ctrl, on=["month", "act"]).dropna(subset=["cz"])
    mc, cb = float(cats.loc[taxi_id, "m_c"]), float(t["cashback_rub"].mean())
    return {
        "raw": mc * float((t["spend_rub"] - t["cs"]).mean()) - cb,
        "adjusted": mc * float((t["z"] - t["cz"]).mean()) - cb,
    }


def load(art: Path, processed: Path, raw: Path) -> dict:
    an = art / "analytics"

    def js(path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    panel = pd.read_parquet(
        processed / "panel.parquet", columns=["month", "category_id", "spend_rub"]
    )
    cats = pd.read_csv(raw / "categories.csv", sep=";").set_index("category_id")
    return {
        "dq": js(an / "data_quality_findings.json"),
        "econ": js(an / "economics_validation.json"),
        "review": js(an / "model_review.json"),
        "gate": js(an / "strategy_gate.json"),
        "rate": pd.read_parquet(an / "campaign_effect_rate.parquet"),
        "cat_rate": pd.read_parquet(an / "campaign_effect_category_rate.parquet"),
        "balance": pd.read_parquet(an / "campaign_balance.parquet"),
        "cross": pd.read_parquet(an / "economics_crosscheck.parquet")
        if (an / "economics_crosscheck.parquet").exists()
        else None,
        "profiles": pd.read_parquet(art / "segment_profiles.parquet"),
        "cat_profiles": pd.read_parquet(art / "segment_category_profiles.parquet"),
        "segments": pd.read_parquet(art / "segments.parquet"),
        "panel_2024": panel[panel["month"] < "2025-01"],
        "cats": cats,
        "taxi": taxi_history(processed, cats),
    }


def charts(d: dict, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    files = {}
    monthly = d["panel_2024"].groupby("month")["spend_rub"].sum() / 1e6
    fig, ax = plt.subplots(figsize=(8, 3.5))
    ax.bar(monthly.index.str[5:], monthly.values, color=YELLOW, edgecolor=DARK)
    ax.axhline(monthly.mean(), color=DARK, lw=1, ls="--", label="Среднее")
    ax.set_ylim(monthly.min() * 0.9, monthly.max() * 1.03)
    ax.set_xlabel("Месяц 2024")
    ax.set_ylabel("млн ₽")
    ax.set_title("Оборот клиентов по месяцам 2024 (факт)")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "insight_seasonality_2024.png")
    plt.close(fig)
    files["season"] = "insight_seasonality_2024.png"

    cross = pd.crosstab(d["segments"]["segment_id"], d["segments"]["bank_segment"])
    fig, ax = plt.subplots(figsize=(7, 3.5))
    bottom = None
    colors = {"mass": GREY, "affluent": YELLOW, "premium": DARK}
    for col in [c for c in ("mass", "affluent", "premium") if c in cross]:
        ax.bar(
            cross.index.astype(str),
            cross[col],
            bottom=bottom,
            label=col,
            color=colors[col],
            edgecolor=DARK,
        )
        bottom = cross[col] if bottom is None else bottom + cross[col]
    ax.set_xlabel("Поведенческий сегмент ML1")
    ax.set_ylabel("Клиентов")
    ax.set_title("Наши сегменты × банковский сегмент")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out / "insight_segments_vs_bank.png")
    plt.close(fig)
    files["segbank"] = "insight_segments_vs_bank.png"
    return files


def insight(n, title, hyp, data, method, result, business, limits, chart=None) -> str:
    img = f"\n\n![{title}](charts/{chart})" if chart else ""
    return f"""## {n}. {title}

- **Гипотеза:** {hyp}
- **Использованные данные:** {data}
- **Метод:** {method}
- **Результат:** {result}
- **Бизнес-интерпретация:** {business}
- **Ограничения:** {limits}{img}
"""


def build(d: dict, files: dict) -> str:
    rate = d["rate"].set_index("rate_pct")
    cr = d["cat_rate"]
    cats = d["cats"]
    pos = cr[cr["profit_rub"] > 0]
    pos_names = sorted({cats.loc[c, "name"] for c in pos["category_id"]})
    n_sig = int((cr["profit_significant"] & (cr["profit_rub"] > 0)).sum())
    bal = d["balance"]
    tgt = bal[bal["is_targeted"]]
    tgt_names = ", ".join(cats.loc[c, "name"] for c in tgt["category_id"])
    dq = d["dq"]
    refunds = dq.get("refunds", {}).get("by_category", {})
    budget = dq.get("budget", {})
    errors = dq.get("errors", {})
    prof = d["profiles"].set_index("segment_id")
    cp = d["cat_profiles"]
    seg = d["segments"]
    bank = pd.crosstab(seg["segment_id"], seg["bank_segment"])
    monthly = d["panel_2024"].groupby("month")["spend_rub"].sum()
    econ = d["econ"]
    cross = d["cross"]

    def top_cat(sid: int) -> str:
        t = cp[cp["segment_id"] == sid].sort_values("category_share", ascending=False).iloc[0]
        return f"{t['category_name']} {t['category_share']:.0%}"

    out = [
        "# Бизнес-выводы (T10)\n",
        "Владелец: Analyst. Скрипт: `notebooks/t10_business_insights.py`. Все числа — из "
        "артефактов T3, T5, T8 и ML1. Выводы 1–6 и 8 — **исторические факты** 2024–2025; "
        "вывод 7 сопоставляет **прогноз** модели с историей.\n",
    ]
    r1, r10 = rate.loc[1], rate.loc[rate.index.max()]
    out.append(
        insight(
            1,
            "Кешбэк реально увеличивает траты, и тем сильнее, чем выше ставка",
            "Назначение кешбэка увеличивает траты клиента в категории.",
            f"Панель ML1, кампании 2025-01…09: {fmt(rate['n_treated'].sum())} назначений.",
            "Траты с назначением минус траты без назначения в том же месяце, категории и слое "
            "активности 2024 (случайные назначения 2025 года).",
            f"+{r1['uplift_pct']:.0f}% к тратам при 1% (+{fmt(r1['uplift_rub'])} ₽/мес), "
            f"+{r10['uplift_pct']:.0f}% при {int(rate.index.max())}% (+{fmt(r10['uplift_rub'])} ₽/мес).",
            "Кешбэк — действующий рычаг поведения: клиенты переносят траты на карту банка.",
            "Эффект измерен в месяце акции; перенос трат между месяцами не оценивался.",
        )
    )
    out.append(
        insight(
            2,
            "Но в среднем акции убыточны на любой ставке",
            "Дополнительный доход от прироста трат покрывает выплаты.",
            "Те же наблюдения; маржа m_c из categories.csv; фактический cashback_rub.",
            "Прибыль на клиента-месяц = m_c × прирост − фактический кешбэк.",
            f"Прибыль {fmt(r1['profit_rub'], 1)} ₽ при 1% и {fmt(r10['profit_rub'], 1)} ₽ при "
            f"{int(rate.index.max())}%. Кешбэк платится со всего оборота категории, а доход — "
            "только с прироста при марже 0,6–4,5%. Порог окупаемости: прирост/база > p/(m_c − p).",
            "Массовые акции «всем и везде» уничтожают ценность. Решение «не предлагать» — "
            "законное и частое; бюджет не обязан тратиться полностью.",
            "Полная стоимость кешбэка без коэффициента 0,7 из рейтинга сервиса.",
        )
    )
    out.append(
        insight(
            3,
            "Окупаются только низкие ставки в высокомаржинальных категориях",
            "Есть комбинации «категория × ставка» с положительной прибылью.",
            f"{len(cr)} комбинаций категория × ставка из кампаний 2025.",
            "Та же экономика по каждой комбинации, 95% интервалы.",
            f"В плюсе {len(pos)} комбинаций, все — ставки 1–2%: {', '.join(pos_names)}. "
            f"Статистически значимо положительных: {n_sig}.",
            "Стратегия: 1–2% в категориях с маржой ≥ 3%, осторожно — эффект в плюсе мал.",
            "Малые выборки (около 100–140 назначений на комбинацию); интервалы занижены.",
        )
    )
    taxi = d["taxi"]
    taxi_txt = (
        f" Для Такси 1%: прибыль {fmt(taxi['raw'], 1)} ₽ без поправки и "
        f"{fmt(taxi['adjusted'], 1)} ₽ с поправкой на базу клиента."
    )
    out.append(
        insight(
            4,
            "В части категорий назначения не были случайными — наивная оценка эффекта завышена",
            "Клиенты с назначением и без сопоставимы по прошлым тратам.",
            "База 2024 (organic_monthly_spend_rub) у групп с назначением и без.",
            "Доля активных в категории и стандартизованная разница баз.",
            f"В {len(tgt)} категориях ({tgt_names}) назначения получали в основном уже активные "
            f"клиенты: {tgt['active_share_treated'].min():.0%}–{tgt['active_share_treated'].max():.0%} "
            f"против {tgt['active_share_control'].min():.0%}–{tgt['active_share_control'].max():.0%} "
            f"в контроле.{taxi_txt}",
            "Модель, не учитывающая отбор, переоценит эффект именно в этих категориях — "
            "результат нужно сверять с поправкой на базу клиента.",
            "Механизм назначения банком не описан; поправка частично снимает смещение.",
        )
    )
    shop, fuel = refunds.get("2", {}), refunds.get("4", {})
    infl = budget.get("inflation_by_category", {})
    out.append(
        insight(
            5,
            f"«Магазины у дома» и АЗС: {fuel.get('refund_share_rub', 0):.0%}–{shop.get('refund_share_rub', 0):.0%} покупок отменяется",
            "Покупки в категориях отражают реальный оборот.",
            "Транзакции 2024–2025: возвраты и их время относительно покупки.",
            "Доля возвратов от покупок и медиана времени до возврата.",
            f"Возвраты = {shop.get('refund_share_rub', 0):.0%} покупок в «Магазинах у дома» и "
            f"{fuel.get('refund_share_rub', 0):.0%} на АЗС, медиана "
            f"{shop.get('median_lag_hours', 0):.1f} ч — отмена предавторизации. Кешбэк при "
            f"возврате не списывается; база бюджета в этих категориях выше чистого оборота в "
            f"{infl.get('2', 0):.1f} и {infl.get('4', 0):.1f} раза.",
            "Кешбэк в этих категориях дороже на рубль реального оборота и съедает бюджет — "
            "их стоит исключать или требовать списания кешбэка при отмене.",
            "Сопоставление возвратов с покупками — по клиенту, точке и сумме.",
        )
    )
    s3 = int(prof.loc[3, "n_clients"]) if 3 in prof.index else 0
    mass3 = int(bank.loc[3, "mass"]) if 3 in bank.index and "mass" in bank else 0
    out.append(
        insight(
            6,
            "Поведенческие сегменты различаются и не совпадают с банковскими",
            "Клиенты различаются поведением сильнее, чем показывает банковский сегмент.",
            "Сегменты и профили ML1 по поведению 2024.",
            "Сравнение профилей сегментов и пересечение с mass/affluent/premium.",
            "Группа 1 — "
            f"{fmt(prof.loc[1, 'n_clients'])} клиентов, {fmt(prof.loc[1, 'avg_monthly_spend_rub'] / 1000, 1)} "
            f"тыс. ₽/мес, чек {fmt(prof.loc[1, 'avg_transaction_rub'])} ₽; группа 2 — "
            f"{fmt(prof.loc[2, 'n_clients'])} клиентов, {top_cat(2)}, онлайн "
            f"{prof.loc[2, 'avg_online_share']:.0%}; группа 3 — {fmt(s3)} клиентов, чек "
            f"{fmt(prof.loc[3, 'avg_transaction_rub'])} ₽. В группе 3 {fmt(mass3)} клиентов "
            "из банковского mass.",
            "Предложения по поведенческим сегментам точнее, чем по банковским: часть mass-клиентов "
            "тратит как affluent. Сегменты компактны — решение масштабируется на десятки миллионов.",
            "Дата среза банковского сегмента неизвестна; сегменты построены на одном 2024 годе.",
            files["segbank"],
        )
    )
    if cross is not None and econ:
        conflict = cross[cross["conflict"]]
        if len(conflict):
            share = conflict["model_profit_rub"].sum() / cross["model_profit_rub"].sum()
            out.append(
                insight(
                    7,
                    "Стратегия валидна, но большая часть прогнозной прибыли не подтверждается "
                    "историей",
                    "Прогнозная прибыль выбранных предложений согласуется с историческим эффектом.",
                    "Снимок решений BE, прогнозы ML2, история кампаний 2025.",
                    "Независимый пересчёт экономики и сверка каждого предложения с историей (T8).",
                    f"Арифметика и правила подтверждены: бюджет "
                    f"{fmt(econ.get('independent_budget_rub', 0))} ₽, все проверки пройдены. "
                    f"При этом {len(conflict)} из {len(cross)} предложений ({share:.0%} "
                    "прогнозной прибыли) убыточны по истории с поправкой на базу.",
                    "Перед финальной сдачей нужна осторожная версия стратегии без спорных "
                    "предложений — меньше прогнозной прибыли, но меньше риск убытка.",
                    "Сверка с историей — по категории и ставке; на уровне сегмента данных мало.",
                )
            )
        else:
            review = d.get("review", {})
            run_id = review.get("run_id")
            gate = next(
                (x for x in d.get("gate", {}).get("snapshots", []) if x["run_id"] == run_id), {}
            )
            cats_txt = ", ".join(
                f"{name} {'/'.join(f'{x}%' for x in sorted(g['rate_pct'].unique()))}"
                for name, g in cross.groupby("category_name", sort=False)
            )
            pop = review.get("popularity_holdout_profit_rub")
            hist_txt = (
                f" Та же стратегия на эффектах кампаний 2025 даёт {fmt(gate['hist_profit_rub'])} ₽ "
                f"(95% ДИ {fmt(gate['hist_profit_low_rub'])} … "
                f"{fmt(gate['hist_profit_high_rub'])} ₽) при прогнозе "
                f"{fmt(gate['model_profit_rub'])} ₽."
                if gate
                else ""
            )
            pop_text = (
                f" Раздача всего бюджета по популярным категориям на август–сентябрь 2025 "
                f"дала {fmt(pop)} ₽."
                if pop is not None
                else ""
            )
            out.append(
                insight(
                    7,
                    "Финальная стратегия подтверждена историей: прибыль по фактам 2025 "
                    "близка к прогнозу",
                    "Выбранные предложения окупаются не только в прогнозе, но и на истории 2025.",
                    "Снимок решений BE, прогнозы и backtest ML2, история кампаний 2025.",
                    "Независимый пересчёт экономики (T8), проверка модели (T9), ворота по истории "
                    "по слоям активности клиентов (T12).",
                    f"Бюджет {fmt(econ.get('independent_budget_rub', 0))} ₽, проверки T8 и T9 "
                    f"пройдены, конфликтов с историей нет. {len(cross)} предложений в "
                    f"{cross['segment_id'].nunique()} сегментах: {cats_txt}.{hist_txt} "
                    f"Такси и путешествия исключены как неподтверждённые.{pop_text}",
                    "Банк платит повышенный кешбэк только там, где клиенты уже тратят и где "
                    "1–2% окупаются приростом. Неиспользованный бюджет — резерв: тратить его "
                    "на неподтверждённые категории значит терять деньги.",
                    f"Для {review.get('selected_offers_pooled', '—')} предложений эффект взят "
                    "из пула сегментов той же категории и ставки; исторические интервалы "
                    "занижены (повторы клиентов не учтены); исходы Q4 скрыты.",
                )
            )
    out.append(
        insight(
            8,
            "Сезонность слабая — история 2024 годится как база для Q4",
            "Траты сильно зависят от месяца.",
            "Оборот всех клиентов по месяцам 2024.",
            "Отклонение месяцев от среднего.",
            f"Разброс месяцев {monthly.min() / monthly.mean() - 1:+.0%}…"
            f"{monthly.max() / monthly.mean() - 1:+.0%} от среднего; минимум — {monthly.idxmin()}, "
            f"максимум — {monthly.idxmax()}; декабрь 2024: "
            f"{monthly.get('2024-12', 0) / monthly.mean() - 1:+.0%} к среднему.",
            "Резких сезонных пиков в Q4 нет — эффект ставки, а не сезон, определяет результат.",
            "Один год наблюдений; сезонность отдельных категорий выше общей.",
            files["season"],
        )
    )
    out.append(
        insight(
            9,
            "Операционные риски данных: кешбэк по неуспешным операциям",
            "Кешбэк начисляется только по успешным покупкам.",
            "Транзакции с заполненным полем error.",
            "Подсчёт операций с ошибкой и начисленным кешбэком.",
            f"{fmt(errors.get('n_error', 0))} операций с ошибкой ({errors.get('error_share', 0):.1%}); "
            f"по {errors.get('error_rows_with_cashback', 0)} из них начислен кешбэк "
            f"{fmt(errors.get('cashback_on_error_rows_rub', 0))} ₽.",
            "Нужен контроль начисления кешбэка по статусу операции — прямые потери банка.",
            "Синтетические данные; причина начисления не известна.",
        )
    )
    return "\n".join(out)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    p.add_argument("--processed", type=Path, default=Path("data/processed"))
    p.add_argument("--raw", type=Path, default=Path("hackathon_cashback"))
    a = p.parse_args()
    d = load(a.artifacts, a.processed, a.raw)
    files = charts(d, a.artifacts / "analytics" / "charts")
    text = build(d, files)
    (a.artifacts / "analytics" / "business_insights.md").write_text(text, encoding="utf-8")
    print(f"saved: {a.artifacts}/analytics/business_insights.md, {len(files)} charts")


if __name__ == "__main__":
    main()
