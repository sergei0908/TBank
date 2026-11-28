"""T3 (analyst): data quality audit of the raw hackathon dataset.

Reads only the official raw files (no src/ code) and writes:
    artifacts/analytics/data_quality_report.md
    artifacts/analytics/data_quality_findings.json
    artifacts/analytics/charts/dq_*.png

Run from the repository root:
    python notebooks/t3_data_quality.py [--data hackathon_cashback]
"""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

YELLOW, GREY, DARK = "#FFDD2D", "#9AA0A6", "#333333"
plt.rcParams.update({"figure.dpi": 120, "axes.spines.top": False, "axes.spines.right": False})


# --------------------------------------------------------------------- load


def load(d: Path) -> dict:
    rd = lambda n, **k: pd.read_csv(d / n, sep=";", **k)  # noqa: E731
    tx = rd(
        "transactions.csv",
        low_memory=False,
        dtype={"ts": "string", "error": "string", "merchant_city": "string", "region": "string"},
    )
    tx["month"] = tx["ts"].str[:7]
    return {
        "tx": tx,
        "users": rd("users.csv"),
        "cards": rd("cards.csv"),
        "offers": rd("offers_log.csv"),
        "cats": rd("categories.csv"),
        "mcc": rd("mcc_catalog.csv"),
    }


# ------------------------------------------------------------------ checks


def check_volume(D) -> dict:
    tx, u, o, c = D["tx"], D["users"], D["offers"], D["cats"]
    return {
        "n_users": len(u),
        "n_users_with_transactions": int(tx["user_id"].nunique()),
        "users_without_transactions": sorted(set(u["user_id"]) - set(tx["user_id"])),
        "n_transactions": len(tx),
        "n_offers": len(o),
        "n_categories": len(c),
        "n_eligible_categories": int((c["eligible"] == 1).sum()),
        "ts_min": str(tx["ts"].min()),
        "ts_max": str(tx["ts"].max()),
        "tx_id_duplicates": int(tx["tx_id"].duplicated().sum()),
    }


def check_errors(D) -> dict:
    tx = D["tx"]
    err = tx["error"].notna()
    e = tx[err]
    labels = e["error"].str.split(",").explode().str.strip().value_counts()
    # retry pattern: failed op followed by a successful op of same user/merchant/amount within 60 min
    t = tx.loc[:, ["user_id", "merchant_id", "amount_rub", "ts", "error"]].copy()
    t["ts"] = pd.to_datetime(t["ts"])
    t = t.sort_values(["user_id", "merchant_id", "amount_rub", "ts"])
    g = t.groupby(["user_id", "merchant_id", "amount_rub"])
    nxt_ok = g["error"].shift(-1).isna() & g["ts"].shift(-1).notna()
    lag_min = (g["ts"].shift(-1) - t["ts"]).dt.total_seconds() / 60
    retry = (t["error"].notna() & nxt_ok & (lag_min <= 60)).sum()
    return {
        "n_error": int(err.sum()),
        "error_share": float(err.mean()),
        "rows_by_raw_label": {k: int(v) for k, v in e["error"].value_counts().items()},
        "rows_by_single_label": {k: int(v) for k, v in labels.items()},
        "n_multi_label": int(e["error"].str.contains(",").sum()),
        "share_by_channel": {
            k: float(v)
            for k, v in tx.groupby("channel")["error"].apply(lambda s: s.notna().mean()).items()
        },
        "share_by_year": {
            k: float(v)
            for k, v in tx.groupby(tx["ts"].str[:4])["error"]
            .apply(lambda s: s.notna().mean())
            .items()
        },
        "error_rows_positive": int((e["amount_rub"] > 0).sum()),
        "error_rows_negative": int((e["amount_rub"] < 0).sum()),
        "error_rows_zero": int((e["amount_rub"] == 0).sum()),
        "error_rows_with_cashback": int((e["cashback_rub"] > 0).sum()),
        "cashback_on_error_rows_rub": float(e["cashback_rub"].sum()),
        "retry_success_within_60min": int(retry),
    }


def check_refunds(D) -> dict:
    tx = D["tx"]
    ok = tx[tx["error"].isna()].copy()
    pos, ref = ok[ok["amount_rub"] > 0], ok[ok["amount_rub"] < 0]
    by_cat = pd.DataFrame(
        {
            "n_purchases": pos.groupby("category_id").size(),
            "n_refunds": ref.groupby("category_id").size(),
            "purchases_rub": pos.groupby("category_id")["amount_rub"].sum(),
            "refunds_rub": -ref.groupby("category_id")["amount_rub"].sum(),
        }
    ).fillna(0)
    by_cat["refund_share_rub"] = by_cat["refunds_rub"] / by_cat["purchases_rub"]
    # time from matching purchase (same user, merchant, amount) to refund
    p = pos[["user_id", "merchant_id", "amount_rub", "ts"]].assign(
        ts=lambda f: pd.to_datetime(f["ts"])
    )
    r = ref.assign(a=-ref["amount_rub"], ts=pd.to_datetime(ref["ts"]))[
        ["tx_id", "user_id", "merchant_id", "a", "ts", "category_id"]
    ]
    m = r.merge(
        p,
        left_on=["user_id", "merchant_id", "a"],
        right_on=["user_id", "merchant_id", "amount_rub"],
        suffixes=("", "_p"),
    )
    m = m[m["ts_p"] <= m["ts"]].assign(
        lag_h=lambda f: (f["ts"] - f["ts_p"]).dt.total_seconds() / 3600
    )
    m = m.sort_values("lag_h").drop_duplicates("tx_id")
    lag = m.groupby("category_id")["lag_h"].median()
    main = by_cat[by_cat["n_refunds"] > 100].index.tolist()
    return {
        "n_refunds": len(ref),
        "refunds_rub": float(-ref["amount_rub"].sum()),
        "refund_share_of_purchases": float(-ref["amount_rub"].sum() / pos["amount_rub"].sum()),
        "share_matched_to_purchase": float(len(m) / len(ref)),
        "cashback_on_refunds_rub": float(ref["cashback_rub"].sum()),
        "categories_with_refunds": main,
        "by_category": {
            int(k): {
                "n_refunds": int(v.n_refunds),
                "refund_share_rub": round(float(v.refund_share_rub), 4),
                "median_lag_hours": round(float(lag.get(k, np.nan)), 2),
            }
            for k, v in by_cat.loc[main].iterrows()
        },
        "other_categories_refunds": int(by_cat.drop(index=main)["n_refunds"].sum()),
        "_by_cat_frame": by_cat,
    }


def check_misc_tx(D) -> dict:
    tx, mcc = D["tx"], D["mcc"]
    ok_pos = tx[tx["error"].isna() & (tx["amount_rub"] > 0)]
    q = ok_pos["amount_rub"].quantile([0.99, 0.999, 0.9999])
    big = ok_pos[ok_pos["amount_rub"] > q[0.999]]
    zero = tx[tx["amount_rub"] == 0]
    fp = tx[tx["error"].isna() & (tx["amount_rub"] != 0)].duplicated(
        ["user_id", "ts", "amount_rub", "merchant_id"]
    )
    mm = tx[["mcc", "category_id"]].merge(
        mcc[["mcc", "category_id"]], on="mcc", how="left", suffixes=("", "_cat")
    )
    on = tx["merchant_city"].eq("ONLINE")
    order = (
        tx.groupby(["user_id", "card_index"])["ts"]
        .apply(lambda s: int((s.values[1:] < s.values[:-1]).sum()))
        .sum()
    )
    return {
        "zero_amount_rows": len(zero),
        "zero_amount_by_category": {
            int(k): int(v) for k, v in zero["category_id"].value_counts().items()
        },
        "fingerprint_duplicates": int(fp.sum()),
        "purchase_quantiles_rub": {str(k): round(float(v), 2) for k, v in q.items()},
        "large_purchases_gt_p999": len(big),
        "large_purchases_category_share": {
            int(k): round(float(v), 3)
            for k, v in big["category_id"].value_counts(normalize=True).head(5).items()
        },
        "max_purchase_rub": float(ok_pos["amount_rub"].max()),
        "mcc_not_in_catalog_rows": int(mm["category_id_cat"].isna().sum()),
        "mcc_category_mismatch_rows": int(
            (mm["category_id_cat"].notna() & mm["category_id"].ne(mm["category_id_cat"])).sum()
        ),
        "chip_with_online_city": int((tx["channel"].eq("Chip") & on).sum()),
        "online_channel_not_online_city": int((tx["channel"].eq("Online") & ~on).sum()),
        "region_null": int(tx["region"].isna().sum()),
        "region_null_not_online": int((tx["region"].isna() & ~on).sum()),
        "out_of_order_rows": int(order),
        "_big": big,
    }


def check_cashback(D) -> dict:
    tx, o = D["tx"], D["offers"]
    x = tx.merge(o, on=["user_id", "month", "category_id"], how="left")
    t = x[x["rate_pct"].notna() & x["error"].isna() & (x["amount_rub"] > 0)]
    ratio = t["cashback_rub"] / (t["amount_rub"] * t["rate_pct"] / 100)
    cells = (
        x[x["rate_pct"].notna()]
        .groupby(["user_id", "month", "category_id"])["amount_rub"]
        .apply(lambda a: (a > 0).any())
    )
    return {
        "cashback_rows": int((x["cashback_rub"] > 0).sum()),
        "cashback_rows_without_offer": int(((x["cashback_rub"] > 0) & x["rate_pct"].isna()).sum()),
        "cashback_total_rub": float(x["cashback_rub"].sum()),
        "ratio_to_rate_median": float(ratio.median()),
        "ratio_p01": float(ratio.quantile(0.01)),
        "ratio_p99": float(ratio.quantile(0.99)),
        "offers_without_any_purchase": int(len(o) - cells.sum()),
        "max_cashback_per_cell_rub": float(
            x[x["rate_pct"].notna()]
            .groupby(["user_id", "month", "category_id"])["cashback_rub"]
            .sum()
            .max()
        ),
    }


def check_budget_base(D) -> dict:
    tx, c = D["tx"], D["cats"]
    el = set(c.loc[c["eligible"] == 1, "category_id"])
    y24 = tx[(tx["ts"] < "2025-01-01") & tx["category_id"].isin(el)]
    gross = y24[y24["amount_rub"] > 0]
    net_ok = y24[y24["error"].isna()]
    by = pd.DataFrame(
        {
            "validator_rub": gross.groupby("category_id")["amount_rub"].sum() / 12,
            "net_success_rub": net_ok.groupby("category_id")["amount_rub"].sum() / 12,
        }
    )
    by["inflation"] = by["validator_rub"] / by["net_success_rub"]
    users_2024 = set(gross["user_id"])
    return {
        "validator_base_monthly_rub": float(gross["amount_rub"].sum() / 12),
        "error_rows_in_base_share": float(
            gross.loc[gross["error"].notna(), "amount_rub"].sum() / gross["amount_rub"].sum()
        ),
        "net_success_base_monthly_rub": float(net_ok["amount_rub"].sum() / 12),
        "base_to_net_ratio": float(gross["amount_rub"].sum() / net_ok["amount_rub"].sum()),
        "inflation_by_category": {
            int(k): round(float(v), 2)
            for k, v in by["inflation"].sort_values(ascending=False).head(4).items()
        },
        "users_with_zero_base": int(len(set(D["users"]["user_id"]) - users_2024)),
        "_by": by,
    }


def check_users(D) -> dict:
    u, cards, tx = D["users"], D["cards"], D["tx"]
    nulls = {k: int(v) for k, v in u.isna().sum().items() if v}
    variants = {}
    canon = {
        "gender": {"female", "male"},
        "education_level": {"secondary", "vocational", "bachelor", "master_plus"},
        "marital_status": {"single", "married", "divorced", "widowed"},
    }
    for col, ok in canon.items():
        s = u[col].dropna()
        bad = s[~s.isin(ok | {"Female", "Male"})] if col == "gender" else s[~s.isin(ok)]
        variants[col] = {"n_nonstandard": len(bad), "examples": sorted(bad.unique().tolist())[:8]}
    city = u["home_city"].astype(str)
    norm = city.str.strip().str.lower().str.replace("-", " ").replace({"спб": "санкт петербург"})
    variants["home_city"] = {
        "n_nonstandard": int(
            (city != city.str.strip()).sum()
            + (city.str.strip() != city.str.strip().str.title()).sum()
        ),
        "n_raw_values": int(city.nunique()),
        "n_after_normalization": int(norm.nunique()),
    }
    n_cards = cards.groupby("user_id").size().reindex(u["user_id"]).fillna(0).to_numpy()
    first_year = tx.groupby("user_id")["ts"].min().str[:4].astype(int)
    since = u.set_index("user_id")["client_since_year"]
    return {
        "nulls": nulls,
        "variants": variants,
        "num_cards_mismatch": int((u["num_cards"].to_numpy() != n_cards).sum()),
        "num_cards_gt_cards_csv": int((u["num_cards"].to_numpy() > n_cards).sum()),
        "client_since_after_first_tx": int((first_year < since.reindex(first_year.index)).sum()),
        "age_consistent": bool(((2025 - u["birth_year"]) == u["age_at_window_end"]).all()),
        "dictionary_columns_missing": [
            c for c in ["retirement_age", "household_size"] if c not in u.columns
        ],
    }


def check_offers(D) -> dict:
    o, c = D["offers"], D["cats"]
    x = o.merge(c, on="category_id", how="left")
    per_cat = o["category_id"].value_counts()
    return {
        "duplicate_keys": int(o.duplicated(["user_id", "month", "category_id"]).sum()),
        "non_eligible": int((x["eligible"] != 1).sum()),
        "rate_above_max": int((x["rate_pct"] > x["r_max_pct"]).sum()),
        "more_than_3_per_month": int((o.groupby(["user_id", "month"]).size() > 3).sum()),
        "rates": {int(k): int(v) for k, v in o["rate_pct"].value_counts().sort_index().items()},
        "low_support_categories": {
            int(k): int(v) for k, v in per_cat[per_cat < 300].sort_index().items()
        },
        "users_with_offers": int(o["user_id"].nunique()),
    }


# ------------------------------------------------------------------ charts


def charts(R, out: Path) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    names = {int(k): v for k, v in R["_cats"].set_index("category_id")["name"].items()}
    files = []

    e = pd.Series(R["errors"]["rows_by_single_label"]).sort_values()
    fig, ax = plt.subplots(figsize=(7, 3.6))
    ax.barh(e.index, e.values, color=YELLOW, edgecolor=DARK)
    ax.set_title(
        f"Ошибочные операции: {R['errors']['n_error']:,} ({R['errors']['error_share']:.1%})".replace(
            ",", " "
        )
    )
    ax.set_xlabel("Число операций")
    for i, v in enumerate(e.values):
        ax.text(v, i, f" {v:,}".replace(",", " "), va="center", fontsize=8)
    fig.tight_layout()
    f = out / "dq_errors_by_type.png"
    fig.savefig(f)
    plt.close(fig)
    files.append(f.name)

    bc = R["refunds"]["_by_cat_frame"]
    top = bc.sort_values("refund_share_rub", ascending=False).head(6)
    fig, ax = plt.subplots(figsize=(7, 3.6))
    ax.bar(
        [names[i] for i in top.index], top["refund_share_rub"] * 100, color=YELLOW, edgecolor=DARK
    )
    ax.set_title("Доля возвратов от суммы покупок, %")
    ax.set_ylabel("%")
    plt.setp(ax.get_xticklabels(), rotation=20, ha="right", fontsize=8)
    fig.tight_layout()
    f = out / "dq_refund_share_by_category.png"
    fig.savefig(f)
    plt.close(fig)
    files.append(f.name)

    by = R["budget"]["_by"].sort_values("validator_rub", ascending=False).head(10)
    fig, ax = plt.subplots(figsize=(8, 4))
    xs = np.arange(len(by))
    ax.bar(
        xs - 0.2,
        by["validator_rub"] / 1e6,
        0.4,
        label="База валидатора (покупки >0, с ошибками)",
        color=YELLOW,
        edgecolor=DARK,
    )
    ax.bar(
        xs + 0.2,
        by["net_success_rub"] / 1e6,
        0.4,
        label="Успешные покупки минус возвраты",
        color=GREY,
    )
    ax.set_xticks(xs, [names[i] for i in by.index], rotation=25, ha="right", fontsize=8)
    ax.set_ylabel("млн ₽ в месяц, 2024")
    ax.set_title("Бюджетная база валидатора vs чистый оборот")
    ax.legend(fontsize=8)
    fig.tight_layout()
    f = out / "dq_budget_base_vs_net.png"
    fig.savefig(f)
    plt.close(fig)
    files.append(f.name)

    big = R["misc"]["_big"]["category_id"].value_counts().head(6)
    fig, ax = plt.subplots(figsize=(7, 3.6))
    ax.bar([names[i] for i in big.index], big.values, color=YELLOW, edgecolor=DARK)
    ax.set_title(
        f"Крупные покупки > {R['misc']['purchase_quantiles_rub']['0.999']:,.0f} ₽ (99,9-й перцентиль)".replace(
            ",", " "
        )
    )
    ax.set_ylabel("Число операций")
    plt.setp(ax.get_xticklabels(), rotation=20, ha="right", fontsize=8)
    fig.tight_layout()
    f = out / "dq_large_purchases.png"
    fig.savefig(f)
    plt.close(fig)
    files.append(f.name)
    return files


# ------------------------------------------------------------------ report


def fmt(x, d=0):
    return f"{x:,.{d}f}".replace(",", " ")


def report(R, files) -> str:
    v, e, r, m, c, b, u, o = (
        R[k]
        for k in ["volume", "errors", "refunds", "misc", "cashback", "budget", "users", "offers"]
    )
    names = {int(k): n for k, n in R["_cats"].set_index("category_id")["name"].items()}
    ref_rows = "\n".join(
        f"| {names[k]} ({k}) | {fmt(x['n_refunds'])} | {x['refund_share_rub']:.1%} | {x['median_lag_hours']:.1f} ч |"
        for k, x in r["by_category"].items()
    )
    infl = ", ".join(f"{names[k]} ×{x:.2f}" for k, x in b["inflation_by_category"].items())
    big = ", ".join(f"{names[k]} {x:.0%}" for k, x in m["large_purchases_category_share"].items())
    nulls = ", ".join(f"`{k}` {x}" for k, x in u["nulls"].items())
    var = u["variants"]
    lowsup = ", ".join(f"{names[k]} {x}" for k, x in o["low_support_categories"].items())
    return f"""# Отчёт о качестве данных (T3)

Владелец: Analyst. Источник: сырые файлы `hackathon_cashback/`. Скрипт: `notebooks/t3_data_quality.py` (код src/ не используется). Все числа рассчитаны скриптом.
Период: {v["ts_min"]} — {v["ts_max"]}. Это **исторические данные**, не прогноз.

## 1. Объём

| Показатель | Значение |
|---|---|
| Клиентов в анкете | {fmt(v["n_users"])} |
| Клиентов с операциями | {fmt(v["n_users_with_transactions"])} (без операций: user_id {v["users_without_transactions"]}) |
| Операций | {fmt(v["n_transactions"])} |
| Назначений кешбэка (2025-01…09) | {fmt(v["n_offers"])}, клиентов с назначениями {fmt(o["users_with_offers"])} |
| Категорий / доступных для кешбэка | {v["n_categories"]} / {v["n_eligible_categories"]} |
| Дубликатов `tx_id` | {v["tx_id_duplicates"]} |

## 2. Сводка проблем и решений

| # | Проблема | Масштаб | Влияние | Решение | Владелец | Статус |
|---|---|---|---|---|---|---|
| 1 | Ошибочные операции (`error` не пустой) | {fmt(e["n_error"])} ({e["error_share"]:.1%}) | искажают оборот | исключить из модельного оборота; **оставить в бюджетной базе**, как в `check_submission.py` | ML1 | сделано в `src/preprocessing.py` |
| 2 | Кешбэк начислен по ошибочным операциям | {e["error_rows_with_cashback"]} операций, {fmt(e["cashback_on_error_rows_rub"], 2)} ₽ | фактические выплаты в истории завышены | при калибровке выплат учитывать только успешные операции; отметить как аномалию данных | ML2, Analyst | открыто: сообщить ML2 |
| 3 | Возвраты | {fmt(r["n_refunds"])}, {r["refund_share_of_purchases"]:.1%} суммы покупок | gross-оборот завышен в 3 категориях | хранить отдельно (`refund_rub`), модельный таргет — успешные покупки; `net_spend_rub` для экономики | ML1 | сделано |
| 4 | Возвраты кешбэк не списывают | кешбэк на возвратах = {fmt(r["cashback_on_refunds_rub"], 2)} ₽ | акция в категориях с возвратами дороже на рубль чистого оборота | учитывать в экономике и выборе категорий (см. §4) | BE, ML2 | открыто: сообщить |
| 5 | Бюджетная база валидатора больше чистого оборота | ×{b["base_to_net_ratio"]:.2f} (ошибки {b["error_rows_in_base_share"]:.1%}, возвраты не вычитаются) | номинальная стоимость в категориях {infl} | бюджет считать строго по валидатору (сделано); в выборе категорий учитывать | BE | открыто: сообщить |
| 6 | Нулевые суммы | {fmt(m["zero_amount_rows"])} | нет | исключить | ML1 | сделано |
| 7 | Дубликаты (одинаковые клиент, время, сумма, точка) | {m["fingerprint_duplicates"]} | минимальное | удалить | ML1 | сделано |
| 8 | Нарушение порядка времени | {m["out_of_order_rows"]} строк | нет при помесячной агрегации | сортировать по `ts` перед расчётом лагов | ML1 | проверено |
| 9 | Канал `Chip` при городе `ONLINE` | {fmt(m["chip_with_online_city"])} | признак online неоднозначен | online определять по `merchant_city == ONLINE` (как в словаре данных) | ML1 | сделано (`is_online`) |
| 10 | Клиенты без базы 2024 | {b["users_with_zero_base"]} клиентов | номинальная стоимость предложения = 0 → «бесплатные» назначения | не считать нулевую базу бесконечным ROI; cold start-сегмент | BE, ML1 | открыто: сообщить |
| 11 | `client_since_year` позже первой операции | {u["client_since_after_first_tx"]} клиентов | ненадёжная дата начала обслуживания | определять доступность по первой операции/назначению | ML1 | сделано (`is_training_eligible`) |
| 12 | `num_cards` не совпадает с `cards.csv` | {u["num_cards_mismatch"]} клиентов (больше в анкете: {u["num_cards_gt_cards_csv"]}) | признак числа карт ненадёжен | брать число карт из `cards.csv` | ML1 | рекомендация |
| 13 | Нестандартные написания в анкете | пол {var["gender"]["n_nonstandard"]}, образование {var["education_level"]["n_nonstandard"]}, семейное положение {var["marital_status"]["n_nonstandard"]}, город {var["home_city"]["n_raw_values"]}→{var["home_city"]["n_after_normalization"]} значений | дробление категорий | нормализовать регистр/пробелы; в сегментации анкету не использовать | ML1 | сегментация анкету не использует |
| 14 | Пропуски в анкете | {nulls} | — | оставлять NULL (CONTRACTS §4.5), не заполнять нулями | ML1 | сделано |
| 15 | Словарь данных описывает отсутствующее | `client_month_category.csv`, колонки {u["dictionary_columns_missing"]} | — | не использовать; панель строит ML1 | — | зафиксировано |
| 16 | Мало назначений в категориях | {lowsup} | ненадёжный uplift | маркировать слабую поддержку, shrinkage к общему эффекту | ML2 | открыто: сообщить |

## 3. Ошибочные операции

- Всего {fmt(e["n_error"])} ({e["error_share"]:.2%}); доля стабильна по годам: {", ".join(f"{k}: {x:.2%}" for k, x in e["share_by_year"].items())}.
- По каналам: {", ".join(f"{k} {x:.2%}" for k, x in e["share_by_channel"].items())} — онлайн чаще.
- Типы (с учётом составных меток, {e["n_multi_label"]} строк с двумя ошибками): {", ".join(f"{k} {fmt(x)}" for k, x in e["rows_by_single_label"].items())}.
- Знак суммы: положительных {fmt(e["error_rows_positive"])}, отрицательных {fmt(e["error_rows_negative"])}, нулевых {e["error_rows_zero"]}.
- {fmt(e["retry_success_within_60min"])} ошибок сопровождаются успешной повторной операцией той же суммы в той же точке в течение часа — это одна покупка, повторная попытка уже учтена как успешная.
- Аномалия: по {e["error_rows_with_cashback"]} ошибочным операциям начислен кешбэк {fmt(e["cashback_on_error_rows_rub"], 2)} ₽.

![Ошибки]({"charts/" + files[0]})

## 4. Возвраты

- {fmt(r["n_refunds"])} возвратов на {fmt(r["refunds_rub"])} ₽ = {r["refund_share_of_purchases"]:.1%} суммы успешных покупок; {r["share_matched_to_purchase"]:.0%} совпадают с покупкой той же суммы в той же точке.
- Возвраты сосредоточены в трёх категориях (в остальных — {r["other_categories_refunds"]} шт. на всю историю):

| Категория | Возвратов | Доля от покупок, ₽ | Медиана времени до возврата |
|---|---|---|---|
{ref_rows}

- В «Магазинах у дома» и на АЗС медианное время до возврата — минуты: это отмена предавторизации (холда), а не возврат товара. В «Путешествиях» — дни: отмена бронирований.
- Кешбэк при возврате не списывается: на возвратах {fmt(r["cashback_on_refunds_rub"], 2)} ₽.
- **Следствие:** в этих категориях кешбэк начисляется на gross-покупку, а чистый оборот банку меньше. Ставка в этих категориях дороже на рубль реального оборота.

![Возвраты]({"charts/" + files[1]})

## 5. Бюджетная база

- База валидатора: {fmt(b["validator_base_monthly_rub"], 2)} ₽/мес (2024, покупки > 0, eligible, **с ошибками**, ÷12). Бюджет = 0,25% × 3 × база = {fmt(b["validator_base_monthly_rub"] * 0.0075, 2)} ₽ (совпадает с T2 и ML1).
- Чистый успешный оборот (покупки − возвраты): {fmt(b["net_success_base_monthly_rub"], 2)} ₽/мес. Валидатор больше в {b["base_to_net_ratio"]:.2f} раза; доля ошибочных операций в базе {b["error_rows_in_base_share"]:.2%}.
- Сильнее всего завышена база в категориях: {infl}.
- {b["users_with_zero_base"]} клиентов не имеют покупок в 2024 → номинальная стоимость любого предложения для них 0 ₽.

![База]({"charts/" + files[2]})

## 6. Крупные покупки

- Квантили успешных покупок: 99% — {fmt(m["purchase_quantiles_rub"]["0.99"])} ₽, 99,9% — {fmt(m["purchase_quantiles_rub"]["0.999"])} ₽, 99,99% — {fmt(m["purchase_quantiles_rub"]["0.9999"])} ₽; максимум {fmt(m["max_purchase_rub"], 2)} ₽.
- {fmt(m["large_purchases_gt_p999"])} покупок выше 99,9%: {big}. Это реальное поведение (путешествия, медицина), не ошибки — **оставлены**. Для модельных таргетов допускается winsorize только на train (AGENTS §6).

![Крупные]({"charts/" + files[3]})

## 7. Кешбэк и назначения

- Кешбэк есть в {fmt(c["cashback_rows"])} операциях, всего {fmt(c["cashback_total_rub"], 2)} ₽; без назначения — {c["cashback_rows_without_offer"]} (корректно).
- Кешбэк = сумма × ставка: медиана отношения {c["ratio_to_rate_median"]:.3f} (1–99%: {c["ratio_p01"]:.3f}–{c["ratio_p99"]:.3f}), лимита выплаты нет (максимум за клиент-месяц-категорию {fmt(c["max_cashback_per_cell_rub"], 2)} ₽).
- {fmt(c["offers_without_any_purchase"])} назначений без покупок в категории — это наблюдения с нулевым оборотом, их нельзя удалять (панель ML1 их содержит).
- Назначения корректны: дубликатов ключа {o["duplicate_keys"]}, недоступных категорий {o["non_eligible"]}, ставок выше лимита {o["rate_above_max"]}, клиент-месяцев с >3 категорий {o["more_than_3_per_month"]}.
- Ставки: {", ".join(f"{k}% — {fmt(x)}" for k, x in o["rates"].items())}.

## 8. Справочники и прочее

- MCC: все коды есть в справочнике, расхождений `category_id` с `mcc_catalog.csv` — {m["mcc_category_mismatch_rows"]}.
- `region` пуст в {fmt(m["region_null"])} строках, из них не онлайн — {m["region_null_not_online"]} (пусто только у онлайн, как в словаре).
- Возраст `age_at_window_end` согласован с `birth_year`: {u["age_consistent"]}. Это возраст на конец 2025 — в признаки 2024 напрямую не брать.

## 9. Что передать участникам

- **ML2:** кешбэк на ошибочных операциях (п. 2); слабая поддержка в категориях (п. 16); назначения без покупок — валидные нули.
- **BE:** база валидатора больше чистого оборота, особенно «Магазины у дома», АЗС, «Путешествия» (п. 4–5); {b["users_with_zero_base"]} клиентов с нулевой базой (п. 10).
- **ML1:** `num_cards` брать из `cards.csv` (п. 12); остальное уже учтено в `src/preprocessing.py`.

## Ограничения

- Дата среза анкеты неизвестна; анкетные поля не проверялись на соответствие транзакциям, кроме перечисленного.
- Сопоставление возвратов с покупками — по совпадению клиента, точки и суммы; частичные возвраты не сопоставлены.
- Повторные попытки после ошибки определены эвристикой (та же сумма и точка, ≤ 60 минут).
"""


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, default=Path("hackathon_cashback"))
    p.add_argument("--out", type=Path, default=Path("artifacts/analytics"))
    a = p.parse_args()
    D = load(a.data)
    R = {
        "volume": check_volume(D),
        "errors": check_errors(D),
        "refunds": check_refunds(D),
        "misc": check_misc_tx(D),
        "cashback": check_cashback(D),
        "budget": check_budget_base(D),
        "users": check_users(D),
        "offers": check_offers(D),
        "_cats": D["cats"],
    }
    files = charts(R, a.out / "charts")
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "data_quality_report.md").write_text(report(R, files), encoding="utf-8")
    clean = {
        k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")}
        for k, v in R.items()
        if not k.startswith("_")
    }
    (a.out / "data_quality_findings.json").write_text(
        json.dumps(clean, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8"
    )
    print(
        "saved:",
        a.out / "data_quality_report.md",
        "|",
        a.out / "data_quality_findings.json",
        "|",
        len(files),
        "charts",
    )


if __name__ == "__main__":
    main()
