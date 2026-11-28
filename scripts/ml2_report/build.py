"""Отчёт по зафиксированному финальному запуску ML2. Запускать из корня TBank."""

import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from src.config import load_config, load_offer_rules
from src.optimizer import optimize_cashback

ML = "ml2-a07a47a71d4e2cfa"
BE = "decision-028032ee7d143a3b"
MODEL = "statistical_uplift"
KEY = ["segment_id", "category_id", "rate_pct"]
OUTPUT = Path("artifacts/runs/ml2_report")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return path.read_text(encoding="utf-8")


def verified(folder, manifest, name):
    path = folder / name
    if not path.is_file():
        raise FileNotFoundError(f"Требуется файл финального запуска: {path}")
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    require(actual == manifest["files"][name]["sha256"], f"Не совпал SHA-256: {path}")
    return path


def money(value, signed=False):
    fmt = "+,.0f" if signed else ",.0f"
    return format(value, fmt).replace(",", " ").replace("-", "−")


def selected_keys(frame):
    return sorted(frame[KEY].itertuples(index=False, name=None))


def replace_paragraph(text, prefixes, replacement):
    """Обновить ровно один известный абзац, сохранив остальную карточку."""
    lines = text.splitlines()
    matches = [i for i, line in enumerate(lines) if line.startswith(prefixes)]
    require(len(matches) == 1, f"Проверь абзац карточки, начинающийся с {prefixes!r}")
    lines[matches[0]] = replacement
    return "\n".join(lines) + "\n"


def main():
    art = Path(os.environ.get("ML2_ARTIFACTS", "artifacts"))
    snap = Path(os.environ.get("BE_SNAPSHOT", f"artifacts/runs/{BE}"))
    ml = json.loads(read_json(art / "ml_handoff.json"))
    be = json.loads(read_json(snap / "manifest.json"))

    require(
        (ml["run_id"], be["run_id"], be["input_run_id"]) == (ML, BE, ML),
        "Проверь пути: нужны финальные ML2 и BE из одной цепочки.",
    )
    require(
        ml["is_mock"] is False and be["is_mock"] is False and ml["selected_model"] == MODEL,
        "Требуется реальный запуск Statistical Uplift.",
    )

    def ml_file(name):
        return verified(art, ml, name)

    def be_file(name):
        return verified(snap, be, name)

    metrics = json.loads(read_json(ml_file("model_metrics.json")))
    holdout = metrics["holdout"]
    policies = holdout["policies"]["vs_no_cashback"]
    pop = policies["popularity_policy"]
    stat = policies[MODEL]

    values = [
        pop["delta_vs_behavior_rub"],
        stat["delta_vs_behavior_rub"],
        *stat["paired_95_ci_rub"],
    ]
    require(
        np.allclose(values, [-127326, 1885, -55851, 56814], rtol=0, atol=0.51)
        and round(100 * pop["coverage"], 1) == 34.8
        and round(100 * stat["coverage"], 1) == 43.2,
        "Исторические оценки или покрытие расходятся с финальными метриками.",
    )

    # Определяем по файлу, на каком сплите получено указанное парное сравнение.
    pair_split = None
    for split, caption in [("holdout", "август–сентябрь"), ("validation", "июль")]:
        pair = metrics[split]["policies"]["catboost_vs_statistical"]
        ci = pair["paired_95_ci_rub"]
        if ci is not None and np.allclose(
            [pair["delta_vs_behavior_rub"], *ci],
            [15349, -24053, 64655],
            rtol=0,
            atol=0.51,
        ):
            pair_split = caption
            break
    require(pair_split is not None, "Парное сравнение из задания не найдено в метриках.")

    # Сценарный анализ. Используются готовые квартальные суммы и расходы BE.
    # Для Statistical Uplift неподдержанный неактивный слой уже имеет нулевой
    # эффект. Разрешение baseline_only меняет допуск, сохраняя денежный прогноз.
    diag = pd.read_parquet(ml_file("segment_support.parquet")).set_index(KEY, verify_integrity=True)
    evidence = pd.read_parquet(ml_file("treatment_support.parquet"))
    active = evidence.loc[evidence.activity_2024.eq(True)].set_index(KEY, verify_integrity=True)
    candidates = pd.read_parquet(be_file("candidates.parquet")).set_index(
        KEY, verify_integrity=True
    )
    require(
        candidates.index.sort_values().equals(diag.index.sort_values()),
        "Сетки положительных сценариев ML2 и BE различаются.",
    )
    diag = diag.reindex(candidates.index)
    require(diag.share_inactive_clients.between(0, 1).all(), "Некорректная доля неактивных.")
    active_ok = active.final_supported.reindex(diag.index).eq(True)
    categories = diag.index.get_level_values("category_id")
    reasons = diag.exclusion_reason.fillna("")
    ml_screen = categories.isin([int(k) for k in ml.get("decision_screens", {})])
    ml_screen = ml_screen | (~reasons.isin(["", "unsupported"])).to_numpy()
    be_screen = candidates.exclusion_reason.eq("excluded_by_scenario").fillna(False)
    be_screen = be_screen | categories.isin(be.get("excluded_category_ids", []))

    published = pd.read_parquet(be_file("recommendations.parquet"))
    budget = json.loads(read_json(be_file("budget_summary.json")))
    cfg = load_config()
    cap = load_offer_rules(cfg)["max_categories_per_client_month"]

    table = [
        "| Порог неактивных | Поддержано ML2 | Выбрано BE | Прогноз прибыли Q4, ₽ |",
        "|---:|---:|---:|---:|",
    ]
    actions = []
    for pct in (15, 25, 35):
        support = active_ok & diag.share_inactive_clients.le(pct / 100) & ~ml_screen
        trial = candidates.copy()
        trial["is_supported"] = support
        trial["is_candidate"] = support & ~be_screen & trial.incremental_profit_rub.gt(0)
        selected, info = optimize_cashback(
            trial.reset_index(), budget["total_budget_rub"], cap, config=cfg
        )
        profit = selected.incremental_profit_rub.sum()

        if pct == 25:
            require(
                np.array_equal(support, diag.is_supported)
                and np.array_equal(trial.is_candidate, candidates.is_candidate),
                "При 25% не воспроизведены исходные флаги поддержки или допуска BE.",
            )
            require(
                selected_keys(selected) == selected_keys(published)
                and abs(profit - budget["incremental_profit_rub"]) < 0.01,
                "При 25% выбор предложений или прибыль расходятся с финальным снимком.",
            )

        table.append(f"| {pct}% | {int(support.sum())} | {len(selected)} | {money(profit, True)} |")
        keys = ", ".join(f"S{s}/C{c}/{r}%" for s, c, r in selected_keys(selected))
        actions.append(f"- **{pct}%** — {keys or 'пустая политика'} ({info['optimizer']}).")

    # Фактическая ставка каждой строки, включая контроль и нулевые расходы.
    bt = pd.read_parquet(ml_file("backtest_results.parquet"))
    bt = bt[bt.model_name.eq(MODEL) & bt.month.isin(["2025-08", "2025-09"])].copy()
    require(
        set(bt.month) == {"2025-08", "2025-09"}
        and not bt.duplicated(["user_id", "category_id", "month"]).any(),
        "Проверь месяцы и уникальность ключей backtest.",
    )
    require(
        np.isfinite(bt[["actual_spend_rub", "predicted_spend_rub"]]).all().all(),
        "В backtest есть пропуски или бесконечные значения.",
    )
    bt["error"] = bt.predicted_spend_rub - bt.actual_spend_rub
    bt["absolute"] = bt.error.abs()
    ref = holdout["models"][MODEL]
    require(
        len(bt) == ref["rows"]
        and np.allclose([bt.absolute.mean(), bt.error.mean()], [ref["mae_rub"], ref["bias_rub"]]),
        "Размер holdout, MAE или смещение расходятся с model_metrics.json.",
    )

    groups = []
    for key in ("segment_id", "category_id"):
        group = (
            bt.groupby(key)
            .agg(n=("error", "size"), mae_rub=("absolute", "mean"), bias_rub=("error", "mean"))
            .rename_axis("id")
            .reset_index()
        )
        groups.append(group.assign(group_by=key))
    errors = pd.concat(groups, ignore_index=True)[["group_by", "id", "n", "mae_rub", "bias_rub"]]

    card_path = Path("docs/model_card.md")
    doc_path = Path("docs/ml2.md")
    card = read_json(card_path)
    card = re.sub(r"statistical_uplift-[0-9a-f]{16}", ml["model_id"], card)

    history = (
        f"Финальный запуск `{ML}`. За август–сентябрь Popularity относительно политики "
        "без кешбэка получила оценку −127 326 ₽ при покрытии 34,8%. Для Statistical Uplift "
        "оценка составила +1 885 ₽ (95% ДИ −55 851…+56 814 ₽) при покрытии 43,2%. "
        "Эти +1 885 ₽ относятся только к 43,2% исторической области за два месяца. "
        "Прибыль стратегии на всей целевой популяции по этой оценке определить нельзя. "
        f"Statistical Uplift оставили по результатам июльской валидации; парное сравнение "
        f"CatBoost минус Statistical Uplift ({pair_split}) дало +15 349 ₽ "
        "(95% ДИ −24 053…+64 655 ₽), поэтому преимущество CatBoost не подтверждено."
    )
    card = replace_paragraph(card, ("Для ранее проверенного снимка", "Финальный запуск"), history)

    support_summary = metrics["segment_support"]
    card = replace_paragraph(
        card,
        "Сценарий проходит",
        "Сценарий проходит проверку при поддержанном активном слое и доле неактивных "
        "не выше 25%. Для неподдержанного неактивного слоя применяется baseline_only "
        "с нулевым эффектом и полной стоимостью кешбэка. "
        f"Из {len(diag)} сценариев правило активности прошли "
        f"{support_summary['meets_activity_rule']}; после фильтров поддержаны "
        f"{int(diag.is_supported.sum())}. Условные интервалы рассчитаны для "
        f"{metrics['bootstrap']['positive_scenarios_with_intervals']} сценариев.",
    )
    require(
        not published.category_id.isin([9, 22]).any(),
        "В финальной политике есть такси или путешествия.",
    )
    card = replace_paragraph(
        card,
        "Decision Engine",
        f"Decision Engine `{BE}` выбрал {len(published)} предложений для "
        f"{budget['n_clients_covered']} клиентов. В CSV {budget['n_submission_rows']} назначений. "
        f"Номинальная стоимость {money(budget['nominal_cost_rub'])} ₽ при лимите "
        f"{money(budget['total_budget_rub'])} ₽. Ожидаемые выплаты "
        f"{money(budget['expected_cashback_cost_rub'])} ₽. Прогноз прибыли за Q4 "
        f"{money(budget['incremental_profit_rub'], True)} ₽.",
    )

    slide = (
        "Внутри слоя активности клиента в категории за 2024 год CUPED корректирует "
        "расходы на предэкспериментальный оборот. Назначения и контроль сравниваются "
        "в одном сегменте, категории и месяце. С учётом проверок аналитика T5, T8 и T12 "
        "такси и путешествия исключены из итоговых предложений: для такси историческое "
        "сравнение ограничено дисбалансом и слабым пересечением групп, для путешествий "
        "оценка чувствительна к редким крупным покупкам."
    )
    begin, end = "<!-- ml2-final-report -->", "<!-- /ml2-final-report -->"
    block = "\n".join(
        [
            begin,
            "## Чувствительность к доле неактивных клиентов",
            "",
            f"ML2 `{ML}`, BE `{BE}`. Сценарий — сегмент × категория × положительная ставка. "
            "Порог относится к доле клиентов сегмента без положительных покупок в категории "
            "за 2024 год. Во всех трёх расчётах зафиксированы прогнозы, бюджет и исключения "
            "финального запуска. При 25% выбранные предложения и прибыль сверены со снимком BE.",
            "",
            *table,
            "",
            "Предложения в формате сегмент / категория / ставка:",
            "",
            *actions,
            "",
            "### Ошибки прогноза",
            "",
            "Фактические назначения и контроль за август–сентябрь. Единица расчёта — "
            "клиент × категория × месяц. Смещение = прогноз − факт; положительное значение "
            "означает завышение расходов. [Таблица](../artifacts/runs/ml2_report/holdout_errors.csv) "
            "и [график](../artifacts/runs/ml2_report/holdout_errors.png).",
            "",
            "### Для слайда",
            "",
            slide,
            end,
        ]
    )
    doc = read_json(doc_path)
    require(doc.count(begin) == doc.count(end) <= 1, "Повреждены маркеры в docs/ml2.md.")
    if begin in doc:
        doc = re.sub(re.escape(begin) + ".*?" + re.escape(end), lambda _: block, doc, flags=re.S)
    else:
        doc = doc.rstrip() + "\n\n" + block + "\n"

    with TemporaryDirectory(dir=".") as temp:
        temp = Path(temp)
        errors.to_csv(temp / "holdout_errors.csv", index=False)
        fig, axes = plt.subplots(1, 2, figsize=(12, 8), layout="constrained")
        for ax, group, title in zip(axes, groups, ["Сегменты", "Категории"]):
            pos = np.arange(len(group))
            ax.barh(pos - 0.19, group.mae_rub, height=0.36, label="MAE")
            ax.barh(pos + 0.19, group.bias_rub, height=0.36, label="Смещение")
            ax.set_yticks(pos, labels=group.id.astype(str))
            ax.axvline(0, color="black", linewidth=0.7)
            ax.set(title=title, xlabel="₽ на клиент × категорию × месяц")
            ax.legend()
        fig.suptitle("Statistical Uplift · август–сентябрь 2025 · смещение = прогноз − факт")
        fig.savefig(temp / "holdout_errors.png", dpi=140)
        plt.close(fig)
        (temp / "card.md").write_text(card, encoding="utf-8")
        (temp / "doc.md").write_text(doc, encoding="utf-8")

        OUTPUT.mkdir(parents=True, exist_ok=True)
        for name, target in [
            ("card.md", card_path),
            ("doc.md", doc_path),
            ("holdout_errors.csv", OUTPUT / "holdout_errors.csv"),
            ("holdout_errors.png", OUTPUT / "holdout_errors.png"),
        ]:
            (temp / name).replace(target)

    print(f"Проверены {ML} и {BE}.")
    print("\n".join(table))
    print(f"Таблица и PNG: {OUTPUT}")


if __name__ == "__main__":
    main()
