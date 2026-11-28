"""T8 (analyst): независимая проверка экономики снимка решений BE (CONTRACTS §12.1, AGENTS §17.4).

Всё пересчитывается своим кодом от официальных файлов (hackathon_cashback/) и таблиц
снимка; код src/ не используется. Формулы — CONTRACTS §9.3:
    nominal  = база валидатора клиента × rate × 3   (официальный бюджет)
    cashback = rate × predicted_spend               (модельные выплаты, ≠ номинал)
    revenue  = m_c × uplift;  profit = revenue − cashback;  ROI = profit / cashback
Дополнительно: сверка выбранных предложений с историей кампаний 2025 (метод T5).

Запуск из корня:
    python notebooks/t8_economics_validation.py --snapshot ПУТЬ_К_СНИМКУ
Выход: artifacts/analytics/economics_validation.json, economics_validation.md,
       economics_crosscheck.parquet
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

TOL_RUB = 1.0


def close(a: float, b: float, tol: float = TOL_RUB) -> bool:
    return bool(abs(float(a) - float(b)) <= tol)


def load_snapshot(path: Path) -> dict:
    snap = {
        name: pd.read_parquet(path / f"{name}.parquet")
        for name in ("segments", "recommendations", "selected_offers", "candidates")
    }
    snap["budget"] = json.loads((path / "budget_summary.json").read_text(encoding="utf-8"))
    snap["manifest"] = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    csv = path / "submission.csv" if (path / "submission.csv").exists() else path / "preview.csv"
    snap["submission"] = pd.read_csv(csv, sep=";")
    snap["submission_path"] = csv
    return snap


def validator_base(raw: Path) -> tuple[pd.DataFrame, float, dict]:
    """База как в check_submission.py: 2024, amount>0, eligible, ошибки включены, /12."""
    rules = json.loads((raw / "offer_rules.json").read_text(encoding="utf-8"))
    cats = pd.read_csv(raw / "categories.csv", sep=";")
    eligible = set(cats.loc[cats["eligible"] == 1, "category_id"])
    tx = pd.read_csv(
        raw / "transactions.csv",
        sep=";",
        usecols=["user_id", "ts", "amount_rub", "category_id"],
        dtype={"user_id": "int32", "ts": "string", "amount_rub": "float64"},
    )
    t0 = tx[(tx["ts"] < "2025-01-01") & (tx["amount_rub"] > 0) & tx["category_id"].isin(eligible)]
    base = (t0.groupby(["user_id", "category_id"])["amount_rub"].sum() / 12.0).rename("s0")
    budget = (
        rules["budget_share_of_organic_spend"]
        * rules["evaluation_horizon_months"]
        * float(base.sum())
    )
    return base.reset_index(), budget, {"rules": rules, "cats": cats}


def check_money(snap: dict, base: pd.DataFrame, budget: float, ctx: dict) -> dict:
    rules, cats = ctx["rules"], ctx["cats"]
    horizon = rules["evaluation_horizon_months"]
    sub = snap["submission"].merge(base, on=["user_id", "category_id"], how="left")
    nominal = float((sub["rate_pct"] / 100 * horizon * sub["s0"].fillna(0)).sum())

    recs = snap["recommendations"]
    recs = recs[recs["is_selected"].astype(bool)] if "is_selected" in recs else recs
    m_c = recs["category_id"].map(cats.set_index("category_id")["m_c"])
    rate = recs["rate_pct"] / 100
    uplift = recs["predicted_spend_rub"] - recs["baseline_spend_rub"]
    cashback = float((rate * recs["predicted_spend_rub"]).sum())
    revenue = float((m_c * uplift).sum())
    profit = revenue - cashback
    b = snap["budget"]
    offers = snap["selected_offers"]
    return {
        "independent_budget_rub": budget,
        "pipeline_budget_rub": float(b["total_budget_rub"]),
        "nominal_cost_rub": nominal,
        "pipeline_nominal_cost_rub": float(b["nominal_cost_rub"]),
        "offers_nominal_cost_rub": float(offers["nominal_cost_rub"].sum()),
        "expected_cashback_rub": cashback,
        "pipeline_expected_cashback_rub": float(b["expected_cashback_cost_rub"]),
        "offers_expected_cashback_rub": float(offers["expected_cashback_cost_rub"].sum()),
        "incremental_revenue_rub": revenue,
        "pipeline_incremental_revenue_rub": float(b["incremental_revenue_rub"]),
        "incremental_profit_rub": profit,
        "pipeline_incremental_profit_rub": float(b["incremental_profit_rub"]),
        "offers_incremental_profit_rub": float(offers["incremental_profit_rub"].sum()),
        "roi_pct": profit / cashback * 100 if cashback else None,
        "pipeline_roi_pct": b.get("roi_pct"),
        "uplift_reconciles": bool(np.allclose(uplift, recs["uplift_rub"])),
        "m_c_matches_catalog": bool(np.allclose(m_c, recs["m_c"])),
    }


def check_segments(snap: dict, users_total: int) -> dict:
    sub, seg = snap["submission"], snap["segments"]
    x = sub.merge(seg[["user_id", "segment_id"]], on="user_id", how="left")
    offer_sets = x.groupby("user_id").apply(
        lambda g: tuple(sorted(zip(g["category_id"], g["rate_pct"], strict=True))),
        include_groups=False,
    )
    per_seg = seg[["user_id", "segment_id"]].join(offer_sets.rename("offers"), on="user_id")
    per_seg["offers"] = per_seg["offers"].apply(lambda v: v if isinstance(v, tuple) else ())
    distinct = per_seg.groupby("segment_id")["offers"].nunique()
    return {
        "segment_consistent": bool((distinct == 1).all()),
        "distinct_offer_sets_per_segment": {int(k): int(v) for k, v in distinct.items()},
        "users_without_segment": int(x["segment_id"].isna().sum()),
        "covered_users": int(sub["user_id"].nunique()),
        "coverage_pct": sub["user_id"].nunique() / users_total * 100,
        "pipeline_coverage_pct": snap["budget"].get("coverage_pct"),
        "duplicate_pairs": int(sub.duplicated(["user_id", "category_id"]).sum()),
        "max_categories_per_user": int(sub.groupby("user_id").size().max()),
    }


def check_baseline(snap: dict, budget: float) -> dict:
    """Наивная политика: каждому сегменту 3 крупнейшие категории (база 2024) по ставке 1%."""
    cand = snap["candidates"]
    one = cand[cand["rate_pct"] == 1].sort_values("baseline_spend_rub", ascending=False)
    naive = one.groupby("segment_id").head(3)
    recs = snap["recommendations"]
    chosen = recs[recs["is_selected"].astype(bool)] if "is_selected" in recs else recs
    return {
        "naive_rule": "top-3 categories by segment baseline spend, 1%",
        "naive_profit_rub": float(naive["incremental_profit_rub"].sum()),
        "naive_nominal_cost_rub": float(naive["nominal_cost_rub"].sum()),
        "naive_within_budget": bool(naive["nominal_cost_rub"].sum() <= budget),
        "selected_profit_rub": float(chosen["incremental_profit_rub"].sum()),
        "no_offer_profit_rub": 0.0,
    }


def run_official(raw: Path, submission: Path) -> dict:
    proc = subprocess.run(
        [sys.executable, str(raw / "check_submission.py"), str(submission), "--data", str(raw)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return {"exit_code": proc.returncode, "output": (proc.stdout + proc.stderr).strip()}


def historical_crosscheck(snap: dict, processed: Path, cats: pd.DataFrame) -> pd.DataFrame:
    """Прибыль выбранных предложений по истории 2025 на клиента-месяц (метод T5)."""
    cols = [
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
    p = pd.read_parquet(processed / "panel.parquet", columns=cols)
    d = p[p["month"].ge("2025-01") & p["eligible"] & p["is_training_eligible"]].copy()
    d["z"] = d["spend_rub"] - d["organic_monthly_spend_rub"]
    d["act"] = d["organic_monthly_spend_rub"].gt(0)
    m_c = cats.set_index("category_id")["m_c"]
    recs = snap["recommendations"]
    recs = recs[recs["is_selected"].astype(bool)] if "is_selected" in recs else recs
    rows = []
    for r in recs.itertuples():
        q = d[d["category_id"] == r.category_id]
        ctrl = (
            q[~q["is_treated"]]
            .groupby(["month", "act"])
            .agg(cz=("z", "mean"), cs=("spend_rub", "mean"))
        )
        t = q[q["rate_pct"] == r.rate_pct].join(ctrl, on=["month", "act"]).dropna(subset=["cz"])
        mc = float(m_c[r.category_id])
        adj = float((t["z"] - t["cz"]).mean()) if len(t) else np.nan
        raw_u = float((t["spend_rub"] - t["cs"]).mean()) if len(t) else np.nan
        cb = float(t["cashback_rub"].mean()) if len(t) else np.nan
        months = 3 * r.n_clients
        rows.append(
            {
                "segment_id": r.segment_id,
                "category_id": r.category_id,
                "category_name": r.category_name,
                "rate_pct": r.rate_pct,
                "model_profit_rub": r.incremental_profit_rub,
                "model_profit_per_client_month_rub": r.incremental_profit_rub / months,
                "model_uplift_per_client_month_rub": r.uplift_rub / months,
                "hist_n_treated": len(t),
                "hist_uplift_adjusted_rub": adj,
                "hist_uplift_raw_rub": raw_u,
                "hist_profit_adjusted_rub": mc * adj - cb,
                "hist_profit_raw_rub": mc * raw_u - cb,
            }
        )
    out = pd.DataFrame(rows)
    out["conflict"] = (out["model_profit_rub"] > 0) & (out["hist_profit_adjusted_rub"] < 0)
    return out


def fmt(x: float, d: int = 2) -> str:
    return f"{x:,.{d}f}".replace(",", " ")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--data", type=Path, default=Path("hackathon_cashback"))
    p.add_argument("--processed", type=Path, default=Path("data/processed"))
    p.add_argument("--out", type=Path, default=Path("artifacts/analytics"))
    a = p.parse_args()

    snap = load_snapshot(a.snapshot)
    base, budget, ctx = validator_base(a.data)
    users_total = len(pd.read_csv(a.data / "users.csv", sep=";", usecols=["user_id"]))
    money = check_money(snap, base, budget, ctx)
    segs = check_segments(snap, users_total)
    naive = check_baseline(snap, budget)
    official = run_official(a.data, snap["submission_path"])
    cross = historical_crosscheck(snap, a.processed, ctx["cats"])

    nominal_ok = (
        close(money["nominal_cost_rub"], money["pipeline_nominal_cost_rub"])
        and close(money["nominal_cost_rub"], money["offers_nominal_cost_rub"])
        and money["nominal_cost_rub"] <= budget
    )
    cashback_ok = (
        close(money["expected_cashback_rub"], money["pipeline_expected_cashback_rub"])
        and close(money["expected_cashback_rub"], money["offers_expected_cashback_rub"])
        and not close(money["expected_cashback_rub"], money["nominal_cost_rub"])
    )
    profit_ok = (
        close(money["incremental_profit_rub"], money["pipeline_incremental_profit_rub"])
        and close(money["incremental_profit_rub"], money["offers_incremental_profit_rub"])
        and money["uplift_reconciles"]
        and money["m_c_matches_catalog"]
    )
    seg_ok = segs["segment_consistent"] and segs["duplicate_pairs"] == 0
    seg_ok = seg_ok and segs["max_categories_per_user"] <= 3 and segs["users_without_segment"] == 0
    base_ok = naive["selected_profit_rub"] >= max(naive["naive_profit_rub"], 0.0)

    warnings = []
    conflicts = cross[cross["conflict"]]
    if len(conflicts):
        share = conflicts["model_profit_rub"].sum() / cross["model_profit_rub"].sum() * 100
        names = ", ".join(
            f"сегм.{int(r.segment_id)} {r.category_name} {int(r.rate_pct)}%"
            for r in conflicts.itertuples()
        )
        warnings.append(
            f"{len(conflicts)} из {len(cross)} выбранных предложений имеют прибыль по модели > 0, "
            f"но отрицательную по истории 2025 с поправкой на базу: {names}. "
            f"Это {share:.0f}% прогнозной прибыли."
        )
    weak = cross[cross["hist_n_treated"] < 30]
    if len(weak):
        warnings.append(
            f"{len(weak)} выбранных предложений опираются на < 30 исторических назначений "
            "в категории и ставке."
        )
    if official["exit_code"] != 0:
        warnings.append("Официальный check_submission.py завершился с ошибкой.")

    result = {
        "independent_budget_rub": round(budget, 2),
        "pipeline_budget_rub": round(money["pipeline_budget_rub"], 2),
        "budget_difference_rub": round(budget - money["pipeline_budget_rub"], 6),
        "budget_matches": close(budget, money["pipeline_budget_rub"]),
        "nominal_cost_verified": nominal_ok,
        "expected_cashback_verified": cashback_ok,
        "incremental_profit_verified": profit_ok,
        "segment_consistency_verified": seg_ok,
        "baseline_comparison_verified": base_ok,
        "warnings": warnings,
    }
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "economics_validation.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    run_id = snap["manifest"].get("run_id")
    cross.insert(0, "run_id", run_id)
    cross.to_parquet(a.out / "economics_crosscheck.parquet", index=False)
    cross_rows = "\n".join(
        f"| {int(r.segment_id)} | {r.category_name} | {int(r.rate_pct)}% | "
        f"{fmt(r.model_profit_per_client_month_rub, 1)} | {r.hist_n_treated} | "
        f"{fmt(r.hist_profit_raw_rub, 1)} | {fmt(r.hist_profit_adjusted_rub, 1)} | "
        f"{'⚠️' if r.conflict else '—'} |"
        for r in cross.itertuples()
    )

    def flag(v: bool) -> str:
        return "✅" if v else "❌"

    md = f"""# Независимая проверка экономики (T8)

Снимок: `{run_id}` (модель `{snap["manifest"].get("selected_model")}`, is_mock={snap["manifest"].get("is_mock")}).
Скрипт: `notebooks/t8_economics_validation.py`. Расчёт от официальных файлов, код `src/` не используется.
Денежные показатели снимка — **прогноз на Q4 2025**; раздел 4 — **история 2025**.

## 1. Итог

| Проверка | Результат |
|---|---|
| Бюджет: {fmt(budget)} ₽ (снимок {fmt(money["pipeline_budget_rub"])} ₽) | {flag(result["budget_matches"])} |
| Номинальная стоимость: {fmt(money["nominal_cost_rub"])} ₽ ≤ бюджета | {flag(nominal_ok)} |
| Ожидаемые выплаты: {fmt(money["expected_cashback_rub"])} ₽ (≠ номиналу) | {flag(cashback_ok)} |
| Доп. прибыль: {fmt(money["incremental_profit_rub"])} ₽, ROI {money["roi_pct"]:.1f}% | {flag(profit_ok)} |
| Одинаковые условия в сегментах, ≤ 3 категорий, нет дублей | {flag(seg_ok)} |
| Лучше наивной политики и «ничего не предлагать» | {flag(base_ok)} |
| Официальный `check_submission.py` (код {official["exit_code"]}) | {flag(official["exit_code"] == 0)} |

## 2. Сверка сумм

| Показатель | Аналитик | budget_summary | Сумма по клиентам |
|---|---|---|---|
| Номинальная стоимость, ₽ | {fmt(money["nominal_cost_rub"])} | {fmt(money["pipeline_nominal_cost_rub"])} | {fmt(money["offers_nominal_cost_rub"])} |
| Ожидаемые выплаты, ₽ | {fmt(money["expected_cashback_rub"])} | {fmt(money["pipeline_expected_cashback_rub"])} | {fmt(money["offers_expected_cashback_rub"])} |
| Доп. доход, ₽ | {fmt(money["incremental_revenue_rub"])} | {fmt(money["pipeline_incremental_revenue_rub"])} | — |
| Доп. прибыль, ₽ | {fmt(money["incremental_profit_rub"])} | {fmt(money["pipeline_incremental_profit_rub"])} | {fmt(money["offers_incremental_profit_rub"])} |
| ROI, % | {money["roi_pct"]:.2f} | {money["pipeline_roi_pct"]:.2f} | — |
| Охват, % | {segs["coverage_pct"]:.2f} | {segs["pipeline_coverage_pct"]:.2f} | — |

Использовано {money["nominal_cost_rub"] / budget * 100:.1f}% бюджета. Наборов предложений в сегментах: {segs["distinct_offer_sets_per_segment"]}.

## 3. Сравнение с простыми политиками (прогноз модели)

| Политика | Прибыль, ₽ | Номинал, ₽ |
|---|---|---|
| Выбранная оптимизатором | {fmt(naive["selected_profit_rub"])} | {fmt(money["nominal_cost_rub"])} |
| Наивная: топ-3 категории сегмента по 1% | {fmt(naive["naive_profit_rub"])} | {fmt(naive["naive_nominal_cost_rub"])} |
| Ничего не предлагать | 0 | 0 |

## 4. Сверка с историей кампаний 2025 (метод T5)

Прибыль на клиента-месяц. «Без поправки» — разница трат с контролем; «с поправкой» —
разница (траты − собственная база 2024), внутри слоя активности. История — по категории и
ставке в целом: внутри одного сегмента назначений слишком мало (9–13 в Такси).

| Сегм. | Категория | Ставка | Модель | Назначений в истории | История без поправки | История с поправкой | Конфликт |
|---|---|---|---|---|---|---|---|
{cross_rows}

## 5. Предупреждения

{chr(10).join("- " + w for w in warnings) if warnings else "- нет"}

## Ограничения

- Историческая прибыль — на клиента с назначением в категории; модель — на всех клиентов сегмента.
- Исторические интервалы не учитывают повторы клиентов; оценки по малым выборкам ненадёжны.
- Проверка подтверждает арифметику и правила, но не точность прогноза ML2.
"""
    (a.out / "economics_validation.md").write_text(md, encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(official["output"])


if __name__ == "__main__":
    main()
