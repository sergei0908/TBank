import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

U, C, M, R, S, Y = "user_id", "category_id", "month", "rate_pct", "segment_id", "spend_rub"
KEY = [U, M, C]
PAIR = [U, C]
MODEL = "organic_monthly_spend_model_rub"
MONTHS = list(pd.period_range("2024-01", "2025-09", freq="M").astype(str))
X = [MODEL, "avg_monthly_spend_rub", "n_active_months", "n_transactions_2024"]


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(data + "\n", encoding="utf-8")
    tmp.replace(path)


def clean(x):
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, np.generic):
        return clean(x.item())
    return None if pd.isna(x) or isinstance(x, float) and not np.isfinite(x) else x


def compare(g, rate):
    t, c = g[g[R] == rate], g[g[R] == 0]
    row = dict(n_t=len(t), n_c=len(c), users_t=t[U].nunique(), users_c=c[U].nunique())
    row["raw_diff_rub"] = t[Y].mean() - c[Y].mean()
    md = (
        pd.concat([t.groupby(M).size(), c.groupby(M).size()], axis=1, keys=["t", "c"])
        .reindex(MONTHS[12:])
        .fillna(0)
    )
    row["monthly_counts"] = md.astype(int).to_dict("index")
    both = md.index[md.min(axis=1) > 0]
    row["months_both"] = len(both)
    t, c = t[t[M].isin(both)], c[c[M].isin(both)]
    row["treated_overlap_share"] = len(t) / row["n_t"] if row["n_t"] else None
    row["overlap_users_t"], row["overlap_users_c"] = t[U].nunique(), c[U].nunique()
    row["screen_pass"] = (
        min(row["overlap_users_t"], row["overlap_users_c"]) >= 30 and len(both) >= 3
    )
    row.update(diff_rub=None, cluster_se_rub=None, smd={}, different_constants=[])
    if not len(both):
        return row
    # ATT по календарным месяцам. Контроль получает структуру месяцев treatment.
    w = md.loc[both, "t"] / len(t)
    influence = []
    for a, sign in [(t, 1), (c, -1)]:
        by = a.groupby(M)[Y]
        v = (a[Y] - by.transform("mean")) * a[M].map(w).astype(float) / by.transform("size")
        influence.append((sign * v).groupby(a[U]).sum())
    row["diff_rub"] = ((t.groupby(M)[Y].mean() - c.groupby(M)[Y].mean()) * w).sum()
    scores = pd.concat(influence, axis=1).fillna(0).sum(axis=1)
    n = len(scores)
    if n > 1 and md.loc[both].min().min() >= 2:
        row["cluster_se_rub"] = np.sqrt(scores.pow(2).sum() * n / (n - 1))
    for x in X:
        moments = []
        for a in (t, c):
            means = a.groupby(M)[x].mean()
            second = a[x].astype(float).pow(2).groupby(a[M]).mean()
            avg = (means * w).sum()
            moments.append((avg, max(0, (second * w).sum() - avg**2)))
        (mt, vt), (mc, vc) = moments
        sd = np.sqrt((vt + vc) / 2)
        if sd > 0:
            row["smd"][x] = (mt - mc) / sd
        elif np.isclose(mt, mc):
            row["smd"][x] = 0.0
        else:
            row["smd"][x] = None
            row["different_constants"].append(x)
    return row


def audit():
    raw = Path("hackathon_cashback")
    if not (raw / "users.csv").exists():
        raw = Path("data/raw")
    users = pd.read_csv(raw / "users.csv", sep=";", usecols=[U])[U]
    cats = pd.read_csv(raw / "categories.csv", sep=";").set_index(C, verify_integrity=True)
    offers = pd.read_csv(raw / "offers_log.csv", sep=";", usecols=KEY + [R])
    rules = json.loads((raw / "offer_rules.json").read_text(encoding="utf-8"))
    rates = sorted(rules["rate_grid_pct"])
    paths = {
        k: Path("data/processed") / (k + ".parquet")
        for k in ["panel", "user_features", "organic_spend"]
    }
    paths["segments"] = Path("artifacts/segments.parquet")
    report = {"contract": "1.1.0", "tables": {}, "checks": {}}
    frames = {}
    for name, path in paths.items():
        a = frames[name] = pd.read_parquet(path)
        key = {"panel": KEY, "organic_spend": PAIR}.get(name, [U])
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        report["tables"][name] = dict(
            rows=len(a),
            sha256=digest,
            schema={f.name: str(f.type) for f in pq.read_schema(path)},
            nulls=a.isna().sum().to_dict(),
            duplicate_keys=a.duplicated(key).sum(),
            null_keys=a[key].isna().any(axis=1).sum(),
        )
    p, f, o, s = (frames[k] for k in ("panel", "user_features", "organic_spend", "segments"))
    checks = report["checks"]
    checks["nonunique_users"] = users.duplicated().sum() + users.isna().sum()
    for k, a in frames.items():
        checks[k + "_user_id_difference"] = len(set(users) ^ set(a[U]))
    for k, a in [("panel", p), ("organic", o)]:
        checks[k + "_category_difference"] = len(set(cats.index) ^ set(a[C]))
    checks["month_difference"] = len(set(MONTHS) ^ set(p[M]))
    expected = len(users) * len(cats) * len(MONTHS)
    report["expected_panel_rows"] = expected
    checks["panel_row_gap_abs"] = abs(expected - len(p))
    checks["organic_row_gap_abs"] = abs(len(users) * len(cats) - len(o))
    checks["invalid_y"] = (~np.isfinite(p[Y]) | p[Y].lt(0) | p[Y].isna()).sum()
    checks["invalid_flags"] = sum(
        (~p[k].isin([True, False])).sum()
        for k in ["is_training_eligible", "is_treated", "eligible"]
    )
    checks["invalid_segment"] = s[[S, "is_cold_start"]].isna().any(axis=1).sum()
    pos = p[R] > 0
    checks["invalid_rates"] = (
        ~p[R].isin([0, *rates])
        | (
            pos
            & (
                (p[M] < "2025-01")
                | p[C].map(cats.eligible).ne(1)
                | p[R].gt(p[C].map(cats.r_max_pct))
            )
        )
    ).sum()
    checks["treated_mismatch"] = p.is_treated.ne(pos).sum()
    checks["category_eligibility_mismatch"] = p.eligible.ne(p[C].map(cats.eligible)).sum()
    checks["duplicate_offer_keys"] = offers.duplicated(KEY).sum()
    logkeys = KEY + [R]
    hist = p.loc[pos, logkeys].drop_duplicates()
    checks["log_panel_disagreement"] = (
        hist.merge(offers[logkeys].drop_duplicates(), how="outer", indicator=True)["_merge"]
        .ne("both")
        .sum()
    )
    if any(checks.values()) or any(
        t["duplicate_keys"] or t["null_keys"] for t in report["tables"].values()
    ):
        return (
            report,
            "Проверки структуры или назначений выявили расхождения. Подробности в checks и tables.",
            False,
        )

    p = p.sort_values([U, C, M])
    base = p[p[M] < "2025-01"]
    category_base = base.groupby(PAIR)[Y].mean()
    leak = report["leakage_mismatches"] = {}

    def mismatch(left, right):
        return int(
            (
                ~np.isclose(
                    left.to_numpy(dtype=float, na_value=np.nan),
                    right.to_numpy(dtype=float, na_value=np.nan),
                    equal_nan=True,
                )
            ).sum()
        )

    organic = o.set_index(PAIR)[MODEL]
    leak["organic_model"] = mismatch(organic, category_base.reindex(organic.index))
    ug = base.groupby(U)
    user_month = base.groupby([U, M])[Y].sum()
    f = f.set_index(U)
    for field, ref in [
        ("avg_monthly_spend_rub", ug[Y].sum() / 12),
        ("n_transactions", ug.n_transactions.sum()),
        ("n_active_months", user_month.gt(0).groupby(level=0).sum()),
    ]:
        leak[field] = mismatch(f[field], ref.reindex(f.index))
    cold = ug[Y].sum().eq(0)
    leak["cold_start"] = mismatch(s.is_cold_start, s[U].map(cold))
    h = p.groupby(PAIR, sort=False)
    for lag in (1, 3, 12):
        leak[f"lag_{lag}"] = mismatch(p[f"spend_lag_{lag}_rub"], h[Y].shift(lag))
    lag1 = h[Y].shift()
    for window in (3, 6):
        roll = lag1.groupby([p[U], p[C]], sort=False).rolling(window).mean()
        leak[f"rolling_{window}"] = mismatch(
            p[f"spend_rolling_{window}_rub"], roll.droplevel([0, 1]).reindex(p.index)
        )
    leak["previous_rate"] = mismatch(p.previous_rate_pct, h[R].shift())
    leak["prior_offers"] = mismatch(
        p.n_previous_offers, h.is_treated.cumsum() - p.is_treated.astype(int)
    )
    leak["organic_visible_early"] = base.organic_monthly_spend_rub.notna().sum()
    if any(leak.values()):
        return (
            report,
            "Реконструкция исторических признаков выявила расхождения. См. leakage_mismatches.",
            False,
        )

    campaign = p[p[M] >= "2025-01"].copy()
    campaign[S] = campaign[U].map(s.set_index(U)[S])
    campaign["cold"] = campaign[U].map(cold)
    simultaneous = campaign.groupby([U, M]).is_treated.sum()
    report["offers_per_user_month"] = simultaneous.value_counts().to_dict()
    report["assigned_without_purchase"] = int((campaign.is_treated & campaign[Y].eq(0)).sum())
    report["assigned_without_payout"] = int(
        (campaign.is_treated & campaign.cashback_rub.eq(0)).sum()
    )
    report["control_with_payout"] = int((~campaign.is_treated & campaign.cashback_rub.ne(0)).sum())
    report["excluded_treated"] = int((campaign.is_treated & ~campaign.is_training_eligible).sum())
    report["assignments"] = (
        campaign.groupby([M, C, R]).size().rename("n").reset_index().to_dict("records")
    )
    report["cold_start"] = (
        campaign.groupby("cold")
        .agg(
            users=(U, "nunique"),
            rows=(Y, "size"),
            treated=("is_treated", "sum"),
            training_rows=("is_training_eligible", "sum"),
            avg_rub=(Y, "mean"),
            zero_share=(Y, lambda v: v.eq(0).mean()),
        )
        .reset_index()
        .to_dict("records")
    )
    y = p[Y]
    report["target"] = dict(
        mean=y.mean(),
        sd=y.std(),
        zero_share=y.eq(0).mean(),
        quantiles=y.quantile([0, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99, 0.999, 1]).to_dict(),
        top_1pct_spend_share=y.nlargest(int(np.ceil(0.01 * len(y)))).sum() / y.sum()
        if y.sum()
        else None,
    )
    report["seasonality"] = (
        p.groupby([M, C])[Y].agg(["mean", "median", "sum"]).reset_index().to_dict("records")
    )
    d = campaign[campaign.eligible & campaign.is_training_eligible].copy()
    d = d.join(organic.rename(MODEL), on=PAIR, validate="many_to_one")
    for dest, src in zip(X[1:], ["avg_monthly_spend_rub", "n_active_months", "n_transactions"]):
        d[dest] = d[U].map(f[src])
    d["previously_treated"] = d.n_previous_offers.gt(0)
    report["carryover"] = (
        d.groupby([R, "previously_treated"])[Y]
        .agg(["size", "mean"])
        .reset_index()
        .to_dict("records")
    )
    train0 = d[(d[M] <= "2025-06") & (d[R] == 0)]
    corr = {}
    for cat, block in train0.groupby(C):
        x, yy = block[MODEL], block[Y]
        corr[cat] = x.corr(yy) if x.nunique() > 1 and yy.nunique() > 1 else None
    report["train_control_cuped_correlation"] = corr
    cells = report["cells"] = []
    groups = d.groupby([S, C])
    for seg in sorted(s[S].unique()):
        for cat, spec in cats[cats.eligible == 1].iterrows():
            g = groups.get_group((seg, cat)) if (seg, cat) in groups.groups else d.iloc[:0]
            for rate in rates:
                if rate <= spec.r_max_pct:
                    cells.append({S: seg, C: cat, R: rate, **compare(g, rate)})

    a = pd.DataFrame(cells)
    smds = [abs(v) for row in cells for v in row["smd"].values() if v is not None]
    lines = [
        f"Панель содержит {len(p):,} строк из {expected:,} ожидаемых. Клиентов {len(users)}, категорий {len(cats)}.",
        f"Средний расход {y.mean():.2f} ₽, медиана {y.median():.2f} ₽, p99 {y.quantile(0.99):.2f} ₽, максимум {y.max():.2f} ₽. Нулевых наблюдений {y.eq(0).mean():.1%}.",
        f"Назначений {len(hist)}, из них без покупок {report['assigned_without_purchase']}. Из обучающей популяции исключено {report['excluded_treated']} назначений.",
        f"Cold Start по покупкам 2024 года у {cold.sum()} клиентов. Клиентских месяцев с несколькими назначениями {(simultaneous > 1).sum()}.",
        f"Из {len(a)} допустимых ячеек у {(a.months_both == 0).sum()} нет общего месяца. Порог 30 клиентов в каждом плече и 3 общих месяца прошли {a.screen_pass.sum()}. Это диагностический порог. Мощность зависит от минимального экономически важного эффекта.",
        f"Среди {len(smds)} определённых сравнений признаков в общих месяцах |SMD| > 0.1 в {sum(v > 0.1 for v in smds)}. Баланс измерен по расходам категории и клиента, частоте и числу активных месяцев за 2024 год.",
        "### Наблюдаемая разность расходов по ставке",
        "| Ставка, % | Ячеек с общими месяцами | Медиана разностей, ₽ | Из них разностей ниже нуля |",
        "|---:|---:|---:|---:|",
    ]
    for rate, block in a.groupby(R):
        delta = pd.to_numeric(block.diff_rub).dropna()
        median = f"{delta.median():.2f}" if len(delta) else "—"
        lines.append(f"| {rate} | {len(delta)} | {median} | {(delta < 0).sum()} |")
    organic_month = base.groupby(M)[Y].mean()
    valid_corr = pd.Series(corr, dtype=float).dropna()
    lines += [
        "",
        f"В 2024 году средний расход на строку панели был минимален в {organic_month.idxmin()} ({organic_month.min():.2f} ₽), максимален в {organic_month.idxmax()} ({organic_month.max():.2f} ₽).",
        f"Доля оборота у верхнего 1% строк: {report['target']['top_1pct_spend_share'] or 0:.1%}.",
        f"Корреляция исходного X CUPED с расходом на контроле train определена для {len(valid_corr)} категорий. Медиана: {valid_corr.median():.3f}."
        if len(valid_corr)
        else "На train корреляция CUPED не определена ни для одной категории.",
        "Внутри ячейки сравниваются ставка и 0 только в общих месяцах с весами по числу назначений ставки. Медиана даёт каждой наблюдаемой ячейке одинаковый вес. Состав категорий и сегментов зависит от ставки. Причинную монотонность из этой таблицы вывести нельзя.",
        "### Архитектура следующего этапа",
        "Для μ₀ сравнить сезонный baseline по тому же месяцу 2024 года со средним категории на контроле. Месячные профили доступны в seasonality. Для Q4 есть один исторический Q4, перенос сезонности требует проверки.",
        "Для CUPED использовать средние расходы клиента в категории за 2024 год. Оценить θ и центрирование на январе–июне 2025 года внутри категории. В июле сравнить дисперсию с исходной оценкой. При нулевой дисперсии X, в том числе в Cold Start, положить θ = 0. Август–сентябрь оставить для финальной временной проверки.",
        "Оценивать разности внутри месяца, сегмента и категории. Для неопределённости учитывать повторное участие клиента. cluster_se_rub условна на веса месяцев. Для сравнения нескольких ставок применять совместный bootstrap по клиентам с пересчётом весов и общим контролем.",
        f"Локальный порог не прошли {len(a) - a.screen_pass.sum()} ячеек. Стягивать локальную оценку к category × rate с весом τ²/(τ² + SE²), оценивать межсегментную дисперсию на train. Проверить силу стягивания в июле. При отсутствии опоры у родителя оставить is_supported=false и эффект NULL. Сохранять знак эффекта.",
        "Отдельно оценить Cold Start и чувствительность к верхнему хвосту. Основная денежная метрика включает все покупки. Проверить перенос между категориями, прошлые назначения и состав клиентов по месяцам. Полнота официального журнала и вероятности рандомизации требуют подтверждения дизайном эксперимента.",
        "Запретить признаки текущего месяца, включая покупки, возвраты, выплату, средний чек и last_purchase_ts. У bank_segment неизвестна дата среза. Для квартального решения зафиксировать историю на 1 октября. Ноябрьские и декабрьские фактические лаги на эту дату недоступны. Реестр validator служит для бюджета.",
    ]
    return report, "\n".join(line if line.startswith("|") else "\n" + line for line in lines), True


if __name__ == "__main__":
    here = Path(__file__).resolve()
    root = here.parent.parent if here.parent.name == "scripts" else here.parent
    if len(sys.argv) > 1:
        root = Path(sys.argv[1]).expanduser().resolve()
    elif not (root / "CONTRACTS.md").is_file():
        if (Path.cwd() / "CONTRACTS.md").is_file():
            root = Path.cwd()
        else:
            value = input("Введите путь к папке TBank с CONTRACTS.md: ").strip()
            root = Path(value.strip('"').strip("'")).expanduser().resolve()
    if not (root / "CONTRACTS.md").is_file():
        sys.exit(f"Файл CONTRACTS.md не найден в {root}")
    os.chdir(root)
    if "Version: 1.1.0" not in Path("CONTRACTS.md").read_text(encoding="utf-8"):
        sys.exit("Требуется CONTRACTS.md 1.1.0")
    dest = root / "scripts/audit_ml2.py"
    if here != dest:
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(here, dest)
    result, body, ok = audit()
    result["status"] = "ok" if ok else "invalid"
    save(
        "artifacts/analytics/ml2_audit.json",
        json.dumps(clean(result), ensure_ascii=False, allow_nan=False, indent=2),
    )
    save("docs/ml2_audit.md", "# Аудит ML2\n\n" + body)
    print(body)
    sys.exit(0 if ok else 1)
