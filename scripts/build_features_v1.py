"""Аналитика v1: чистка данных и таблицы признаков для ML-команды.

Запуск из папки Tbank_xaxaton:
    python scripts/build_features_v1.py

Результат в папке artifacts/analytics/legacy_v1/:
    client_month_category.csv  клиент × месяц × категория: оборот, возвраты, кешбэк, назначенная ставка
    user_features.csv          одна строка на клиента: анкета (почищенная) + поведение в 2024 году
    budget_base.csv            база бюджета s0 (как в check_submission.py) по клиенту и категории
    data_report.txt            что почистили и ключевые цифры
"""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

BASE_MONTHS = range(1, 13)       # 2024: акций не было
CAMPAIGN_MONTHS = range(13, 22)  # 2025-01..09: случайные акции


def month_index(ym: pd.Series) -> pd.Series:
    """'2024-01' -> 1, '2025-09' -> 21"""
    y = ym.str.slice(0, 4).astype(int)
    m = ym.str.slice(5, 7).astype(int)
    return (y - 2024) * 12 + m


# ---------------------------------------------------------------- загрузка

def load(data_dir: Path):
    rd = lambda name, **kw: pd.read_csv(data_dir / name, sep=";", **kw)
    tx = rd("transactions.csv", low_memory=False)
    users = rd("users.csv")
    cards = rd("cards.csv")
    offers = rd("offers_log.csv")
    cats = rd("categories.csv")
    return tx, users, cards, offers, cats


# ---------------------------------------------------------------- чистка

def clean_transactions(tx: pd.DataFrame, report: list) -> pd.DataFrame:
    n0 = len(tx)
    failed = tx["error"].notna()
    zero = tx["amount_rub"] == 0
    report.append(f"операций всего: {n0:,}")
    report.append(f"  с ошибкой (не прошли, удалены): {failed.sum():,} ({failed.mean():.1%})")
    report.append(f"  нулевая сумма (удалены): {zero.sum():,}")
    tx = tx[~failed & ~zero].copy()
    dup = tx.duplicated(["user_id", "ts", "amount_rub", "merchant_id"])
    report.append(f"  дубликаты (удалены): {dup.sum():,}")
    tx = tx[~dup]
    tx["ts"] = pd.to_datetime(tx["ts"], format="%Y-%m-%d %H:%M")
    tx = tx.sort_values(["user_id", "ts"], kind="stable")
    tx["month_index"] = (tx["ts"].dt.year - 2024) * 12 + tx["ts"].dt.month
    tx["is_refund"] = tx["amount_rub"] < 0
    report.append(f"  возвраты (оставлены отдельно, refund_rub): {tx['is_refund'].sum():,}")
    q = tx.loc[~tx["is_refund"], "amount_rub"].quantile(0.999)
    report.append(f"  крупные покупки > 99.9% ({q:,.0f} ₽) оставлены, в основном Путешествия — это реальное поведение")
    report.append(f"операций после чистки: {len(tx):,}")
    return tx


def _norm(s: pd.Series) -> pd.Series:
    return s.astype("string").str.strip().str.lower()


def clean_users(users: pd.DataFrame, cards: pd.DataFrame, report: list) -> pd.DataFrame:
    u = users.copy()
    u["gender"] = _norm(u["gender"]).map({"female": "F", "f": "F", "male": "M", "m": "M"})
    for c in ["education_level", "marital_status", "housing_type", "employment_type", "segment"]:
        u[c] = _norm(u[c]).fillna("unknown")
    city = u["home_city"].astype("string").str.strip().str.replace("-", " ").str.title()
    city = city.replace({"Спб": "Санкт Петербург"}).str.replace(" ", "-", regex=False)
    city = city.replace({"Нижний-Новгород": "Нижний Новгород", "Набережные-Челны": "Набережные Челны", "Ростов-На-Дону": "Ростов-на-Дону"})
    u["home_city"] = city
    u["income_isna"] = u["income_rub_year"].isna().astype(int)
    u["income_rub_year"] = u["income_rub_year"].fillna(
        u.groupby(["employment_type", "segment"])["income_rub_year"].transform("median"))
    u["children_isna"] = u["children_under18"].isna().astype(int)
    u["children_under18"] = u["children_under18"].fillna(0)
    u["has_car"] = u["has_car"].fillna(0)
    u["debt_to_income"] = u["total_debt_rub"] / u["income_rub_year"].replace(0, np.nan)
    u["years_in_bank"] = 2025 - u["client_since_year"]

    c = cards.assign(is_credit=cards["card_type"].eq("Credit"))
    card_f = c.groupby("user_id").agg(n_credit_cards=("is_credit", "sum"),
                                      credit_limit_rub=("credit_limit_rub", "sum")).reset_index()
    u = u.merge(card_f, on="user_id", how="left")
    report.append("анкета: нормализованы регистр/пробелы (gender, education, marital, city), "
                  "пропуски дохода — медиана по (занятость, сегмент) + флаг, дети/машина — 0 + флаг")
    return u


# ---------------------------------------------------------------- таблицы

def build_cmc(tx: pd.DataFrame, offers: pd.DataFrame, cats: pd.DataFrame, users: pd.DataFrame) -> pd.DataFrame:
    """Полная сетка клиент × месяц × категория (eligible), нули там, где покупок не было."""
    eligible = cats.loc[cats["eligible"] == 1, "category_id"]
    t = tx[tx["category_id"].isin(eligible)]
    agg = t.groupby(["user_id", "month_index", "category_id"]).agg(
        n_tx=("amount_rub", lambda a: (a > 0).sum()),
        spend_rub=("amount_rub", lambda a: a[a > 0].sum()),
        refund_rub=("amount_rub", lambda a: -a[a < 0].sum()),
        cashback_rub=("cashback_rub", "sum"),
    ).reset_index()

    grid = pd.MultiIndex.from_product(
        [users["user_id"], range(1, 22), eligible], names=["user_id", "month_index", "category_id"]
    ).to_frame(index=False)
    cmc = grid.merge(agg, how="left").fillna(0)

    o = offers.assign(month_index=month_index(offers["month"]))[["user_id", "month_index", "category_id", "rate_pct"]]
    cmc = cmc.merge(o, how="left")
    cmc["rate_pct"] = cmc["rate_pct"].fillna(0)
    cmc["has_offer"] = (cmc["rate_pct"] > 0).astype(int)
    cmc["period"] = np.where(cmc["month_index"] <= 12, "base_2024", "campaign_2025")

    # базовый уровень клиента в категории за 2024 — главный ориентир для uplift
    base = (cmc[cmc["month_index"] <= 12].groupby(["user_id", "category_id"])["spend_rub"].mean()
            .rename("base_spend_2024_mean"))
    cmc = cmc.merge(base.reset_index(), how="left")
    int_cols = ["n_tx", "rate_pct"]
    cmc[int_cols] = cmc[int_cols].astype(int)
    return cmc


def build_user_features(u: pd.DataFrame, tx: pd.DataFrame, cmc: pd.DataFrame, cats: pd.DataFrame) -> pd.DataFrame:
    b = tx[tx["month_index"] <= 12]           # только 2024 — без влияния акций
    buys = b[~b["is_refund"]]
    ref_date = pd.Timestamp("2025-01-01")
    beh = buys.groupby("user_id").agg(
        tx_2024=("amount_rub", "size"),
        spend_2024=("amount_rub", "sum"),
        avg_check_2024=("amount_rub", "mean"),
        active_months_2024=("month_index", "nunique"),
        recency_days=("ts", lambda d: (ref_date - d.max()).days),
        n_merchants_2024=("merchant_id", "nunique"),
        n_categories_2024=("category_id", "nunique"),
    )
    beh["spend_month_2024"] = beh["spend_2024"] / 12
    ch = pd.crosstab(buys["user_id"], buys["channel"], normalize="index").add_prefix("share_ch_")
    refunds = b[b["is_refund"]].groupby("user_id")["amount_rub"].sum().abs().rename("refund_2024")
    online = buys.assign(online=buys["merchant_city"].eq("ONLINE")).groupby("user_id")["online"].mean().rename("share_online")

    # среднемесячные траты и доли по категориям (2024)
    slug = cats.set_index("category_id")["slug"]
    base = cmc[cmc["month_index"] <= 12].groupby(["user_id", "category_id"])["spend_rub"].mean().unstack(fill_value=0)
    share = base.div(base.sum(axis=1).replace(0, np.nan), axis=0)
    base.columns = [f"spend_m_{slug[c]}" for c in base.columns]
    share.columns = [f"share_{slug[c]}" for c in share.columns]

    # тренд: траты 2 полугодие / 1 полугодие 2024
    h = buys.assign(h2=buys["month_index"] > 6).groupby(["user_id", "h2"])["amount_rub"].sum().unstack(fill_value=0)
    trend = (h[True] / h[False].replace(0, np.nan)).rename("trend_h2_h1_2024")

    f = (u.set_index("user_id")
         .join([beh, ch, refunds, online, trend, base, share])
         .reset_index())
    f["refund_2024"] = f["refund_2024"].fillna(0)
    f["refund_ratio_2024"] = f["refund_2024"] / f["spend_2024"].replace(0, np.nan)
    f["spend_to_income"] = f["spend_2024"] / f["income_rub_year"].replace(0, np.nan)
    f["has_history_2024"] = f["tx_2024"].notna().astype(int)
    return f


def build_budget_base(tx_raw: pd.DataFrame, cats: pd.DataFrame) -> tuple[pd.DataFrame, float]:
    """Ровно как в check_submission.py: 2024, amount>0, eligible, сумма / 12. Ошибки НЕ исключаются."""
    el = cats.loc[cats["eligible"] == 1, "category_id"]
    t0 = tx_raw[(tx_raw["ts"] < "2025-01-01") & (tx_raw["amount_rub"] > 0) & tx_raw["category_id"].isin(el)]
    s0 = (t0.groupby(["user_id", "category_id"])["amount_rub"].sum() / 12.0).rename("s0").reset_index()
    return s0, float(s0["s0"].sum())


# ---------------------------------------------------------------- main

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, default=Path("hackathon_cashback"))
    p.add_argument("--out", type=Path, default=Path("artifacts/analytics/legacy_v1"))
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    report = []

    tx_raw, users, cards, offers, cats = load(a.data)
    s0, s0_total = build_budget_base(tx_raw, cats)
    tx = clean_transactions(tx_raw, report)
    u = clean_users(users, cards, report)
    cmc = build_cmc(tx, offers, cats, u)
    feats = build_user_features(u, tx, cmc, cats)

    cmc.to_csv(a.out / "client_month_category.csv", index=False, float_format="%.2f")
    feats.to_csv(a.out / "user_features.csv", index=False, float_format="%.4f")
    s0.to_csv(a.out / "budget_base.csv", index=False, float_format="%.4f")

    for share in (0.0025, 0.004):
        report.append(f"бюджет при доле {share:.2%}: {share * 3 * s0_total:,.0f} ₽ на квартал "
                      f"(база s0 = {s0_total:,.0f} ₽/мес)")
    report.append(f"client_month_category: {cmc.shape}, user_features: {feats.shape}")
    (a.out / "data_report.txt").write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))


if __name__ == "__main__":
    main()
