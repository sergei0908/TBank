"""Build the historical panel and the independent validator ledger."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

PANEL_KEY = ["user_id", "month", "category_id"]
ORGANIC_KEY = ["user_id", "category_id"]
BASE_START, BASE_END = "2024-01", "2024-12"
CAMPAIGN_START, HISTORY_END = "2025-01", "2025-09"
MONTHS = pd.period_range(BASE_START, HISTORY_END, freq="M").astype(str)
TRANSACTION_DTYPES = {
    "tx_id": "int64", "user_id": "int32", "card_index": "int32", "ts": "string",
    "category_id": "int32", "amount_rub": "float64", "cashback_rub": "float64",
    "channel": "string", "merchant_city": "string", "merchant_id": "int64",
    "error": "string",
}
CLEAN_COLUMNS = [
    "tx_id", "user_id", "card_index", "ts", "month", "category_id",
    "amount_rub", "cashback_rub", "channel", "is_refund", "is_online",
]


def _unique(frame: pd.DataFrame, key: list[str], source: str) -> None:
    if frame[key].isna().any().any() or frame.duplicated(key).any():
        raise ValueError(f"{source}: null or duplicate key {key}")


def _known(values: pd.Series, reference: pd.Series, source: str) -> None:
    unknown = values[~values.isin(reference)].unique()
    if len(unknown):
        raise ValueError(f"{source}: unknown identifiers {unknown[:10].tolist()}")


def read_dimensions(data_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read dimensions used by the panel and by ML1 consumers."""
    users = pd.read_csv(data_dir / "users.csv", sep=";", usecols=[
        "user_id", "segment", "client_since_year",
    ], dtype={"user_id": "int32", "segment": "string", "client_since_year": "Int16"})
    categories = pd.read_csv(data_dir / "categories.csv", sep=";", dtype={
        "category_id": "int32", "name": "string", "slug": "string",
        "eligible": "int8", "m_c": "float64", "r_max_pct": "int16",
    })
    _unique(users, ["user_id"], "users.csv")
    _unique(categories, ["category_id"], "categories.csv")
    if not categories["eligible"].isin([0, 1]).all():
        raise ValueError("categories.csv: eligible must be 0 or 1")
    categories["eligible"] = categories["eligible"].astype(bool)
    return users, categories


def _read_offers(
    data_dir: Path, users: pd.DataFrame, categories: pd.DataFrame, rules: dict,
) -> pd.DataFrame:
    offers = pd.read_csv(data_dir / "offers_log.csv", sep=";", dtype={
        "user_id": "int32", "category_id": "int32", "month": "string", "rate_pct": "int16",
    })
    _unique(offers, PANEL_KEY, "offers_log.csv")
    _known(offers["user_id"], users["user_id"], "offers_log.csv user_id")
    checked = offers.merge(categories[["category_id", "eligible", "r_max_pct"]],
                           on="category_id", how="left", validate="many_to_one")
    valid = (
        checked["eligible"].eq(True)
        & checked["rate_pct"].isin(rules["rate_grid_pct"])
        & checked["rate_pct"].le(checked["r_max_pct"])
        & checked["month"].isin(MONTHS[12:])
    )
    if not valid.all():
        raise ValueError("offers_log.csv: invalid month, category or rate")
    return offers


def _clean(raw: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    failed = raw["error"].fillna("").str.strip().ne("")
    zero_amount = raw["amount_rub"].eq(0)
    duplicated_ids = raw["tx_id"].duplicated(keep=False)
    repeated = raw.loc[duplicated_ids]
    if repeated.drop_duplicates().duplicated("tx_id").any():
        raise ValueError("transactions.csv: conflicting records for one tx_id")

    clean = raw.loc[
        ~failed & ~zero_amount & ~raw["tx_id"].duplicated(),
        [*TRANSACTION_DTYPES.keys(), "month"],
    ].copy()
    # Match the analyst's v1 rule for records with distinct ids and identical
    # purchase fingerprints. Keep the first input record deterministically.
    fingerprint = ["user_id", "ts", "amount_rub", "merchant_id"]
    duplicate_events = clean.duplicated(fingerprint)
    clean = clean.loc[~duplicate_events].copy()
    clean["is_refund"] = clean["amount_rub"].lt(0)
    clean["is_online"] = clean["merchant_city"].eq("ONLINE").fillna(False).astype(bool)
    quality = {
        "n_error_transactions": int(failed.sum()),
        "n_zero_transactions": int(zero_amount.sum()),
        "n_duplicates": int(duplicated_ids.sum() - repeated["tx_id"].nunique()
                            + duplicate_events.sum()),
        "n_refunds": int(clean["is_refund"].sum()),
    }
    return clean[CLEAN_COLUMNS], quality


def _make_panel(
    clean: pd.DataFrame, users: pd.DataFrame, categories: pd.DataFrame, offers: pd.DataFrame,
) -> pd.DataFrame:
    transactions = clean.assign(
        spend_rub=clean["amount_rub"].clip(lower=0),
        refund_rub=-clean["amount_rub"].clip(upper=0),
        is_purchase=~clean["is_refund"],
        is_online_purchase=clean["is_online"] & ~clean["is_refund"],
        purchase_ts=clean["ts"].where(~clean["is_refund"]),
    )
    monthly = transactions.groupby(PANEL_KEY, sort=False, observed=True).agg(
        spend_rub=("spend_rub", "sum"),
        refund_rub=("refund_rub", "sum"),
        cashback_rub=("cashback_rub", "sum"),
        n_transactions=("is_purchase", "sum"),
        n_refunds=("is_refund", "sum"),
        n_online_transactions=("is_online_purchase", "sum"),
        last_purchase_ts=("purchase_ts", "max"),
    )

    grid = pd.MultiIndex.from_product(
        [users["user_id"].sort_values(), MONTHS, categories["category_id"].sort_values()],
        names=PANEL_KEY,
    ).to_frame(index=False).astype({"user_id": "int32", "month": "string", "category_id": "int32"})
    panel = grid.merge(monthly.reset_index(), on=PANEL_KEY, how="left", validate="one_to_one")
    panel = panel.merge(offers, on=PANEL_KEY, how="left", validate="one_to_one")
    panel = panel.merge(categories[["category_id", "m_c", "eligible", "r_max_pct"]],
                        on="category_id", how="left", validate="many_to_one")
    amounts = ["spend_rub", "refund_rub", "cashback_rub"]
    counts = ["n_transactions", "n_refunds", "n_online_transactions"]
    panel[amounts] = panel[amounts].fillna(0)
    panel[counts] = panel[counts].fillna(0).astype("int32")
    panel["rate_pct"] = panel["rate_pct"].fillna(0).astype("int16")
    panel["is_treated"] = panel["rate_pct"].gt(0)
    panel["net_spend_rub"] = panel["spend_rub"] - panel["refund_rub"]
    panel["avg_transaction_rub"] = np.divide(
        panel["spend_rub"].to_numpy(), panel["n_transactions"].to_numpy(),
        out=np.zeros(len(panel)), where=panel["n_transactions"].to_numpy() > 0,
    )
    first_transaction = clean.groupby("user_id")["month"].min()
    first_offer = offers.groupby("user_id")["month"].min()
    start_year = panel["user_id"].map(users.set_index("user_id")["client_since_year"])
    # A year-only date confirms eligibility from the following January.
    # Earlier eligibility requires evidence strictly before the target month.
    panel["is_training_eligible"] = (
        start_year.lt(panel["month"].str[:4].astype("int16")).fillna(False)
        | panel["user_id"].map(first_transaction).lt(panel["month"]).fillna(False)
        | panel["user_id"].map(first_offer).lt(panel["month"]).fillna(False)
    ).astype(bool)
    return _add_panel_history(panel)


def _add_panel_history(panel: pd.DataFrame) -> pd.DataFrame:
    # The panel is ordered by month within each client/category. Rolling means
    # include calendar months with zero purchases and exclude the target month.
    groups = panel.groupby(ORGANIC_KEY, sort=False, observed=True)
    for lag in (1, 3, 12):
        panel[f"spend_lag_{lag}_rub"] = groups["spend_rub"].shift(lag)
    previous_spend = panel["spend_lag_1_rub"].groupby(
        [panel["user_id"], panel["category_id"]], sort=False,
    )
    for window in (3, 6):
        panel[f"spend_rolling_{window}_rub"] = (
            previous_spend.rolling(window).mean().droplevel([0, 1])
        )
    panel["n_transactions_lag_1"] = groups["n_transactions"].shift(1).astype("Int32")
    panel["previous_rate_pct"] = groups["rate_pct"].shift(1).astype("Int16")
    panel["n_previous_offers"] = (groups["is_treated"].cumsum() - panel["is_treated"]).astype("int32")
    past_category_spend = panel["spend_rolling_3_rub"]
    past_client_spend = past_category_spend.groupby([panel["user_id"], panel["month"]]).transform("sum")
    panel["category_share"] = past_category_spend.div(past_client_spend.replace(0, np.nan))
    return panel


def _organic_spend(raw: pd.DataFrame, panel: pd.DataFrame, categories: pd.DataFrame) -> pd.DataFrame:
    eligible_ids = categories.loc[categories["eligible"], "category_id"]
    validator_mask = (
        raw["ts"].lt(pd.Timestamp(CAMPAIGN_START))
        & raw["amount_rub"].gt(0)
        & raw["category_id"].isin(eligible_ids)
    )
    validator = raw.loc[validator_mask].groupby(ORGANIC_KEY)["amount_rub"].sum().div(12)
    organic = (panel.loc[panel["month"].le(BASE_END)]
               .groupby(ORGANIC_KEY, sort=False)["spend_rub"].sum().div(12)
               .rename("organic_monthly_spend_model_rub").reset_index())
    organic = organic.join(validator.rename("organic_monthly_spend_validator_rub"), on=ORGANIC_KEY)
    organic["organic_monthly_spend_validator_rub"] = organic[
        "organic_monthly_spend_validator_rub"
    ].fillna(0)
    return organic.merge(categories[["category_id", "eligible"]], on="category_id",
                         validate="many_to_one")


def preprocess(data_dir: Path | str, output_dir: Path | str) -> dict:
    """Read immutable CSV inputs and write the three contract Parquet tables."""
    data_dir, output_dir = Path(data_dir), Path(output_dir)
    rules = json.loads((data_dir / "offer_rules.json").read_text(encoding="utf-8"))
    users, categories = read_dimensions(data_dir)
    offers = _read_offers(data_dir, users, categories, rules)
    raw = pd.read_csv(data_dir / "transactions.csv", sep=";", dtype=TRANSACTION_DTYPES,
                      usecols=list(TRANSACTION_DTYPES))
    _known(raw["user_id"], users["user_id"], "transactions.csv user_id")
    _known(raw["category_id"], categories["category_id"], "transactions.csv category_id")
    if not np.isfinite(raw[["amount_rub", "cashback_rub"]].to_numpy()).all():
        raise ValueError("transactions.csv: amounts must be finite")
    raw["month"] = raw["ts"].str[:7]
    if not raw["month"].isin(MONTHS).all():
        raise ValueError("transactions.csv: transaction outside allowed history")
    raw["ts"] = pd.to_datetime(raw["ts"], format="%Y-%m-%d %H:%M", errors="raise")
    clean, cleaning_quality = _clean(raw)
    panel = _make_panel(clean, users, categories, offers)
    organic = _organic_spend(raw, panel, categories)
    panel["organic_monthly_spend_rub"] = (
        panel.join(organic.set_index(ORGANIC_KEY)["organic_monthly_spend_model_rub"],
                   on=ORGANIC_KEY, validate="many_to_one")["organic_monthly_spend_model_rub"]
        .where(panel["month"].ge(CAMPAIGN_START))
    )
    history_users = panel.loc[panel["month"].le(BASE_END) & panel["n_transactions"].gt(0), "user_id"]
    budget = (organic["organic_monthly_spend_validator_rub"].sum()
              * rules["evaluation_horizon_months"] * rules["budget_share_of_organic_spend"])
    campaign = panel["month"].ge(CAMPAIGN_START)
    quality = {
        "n_users": len(users), "n_transactions_raw": len(raw),
        "n_transactions_clean": len(clean), "n_users_without_history": len(users) - history_users.nunique(),
        "n_offers": len(offers), "n_categories": len(categories),
        "n_eligible_categories": int(categories["eligible"].sum()), "total_budget_rub": float(budget),
        **cleaning_quality,
        "n_panel_rows": len(panel),
        "n_campaign_rows_not_training_eligible": int((campaign & ~panel["is_training_eligible"]).sum()),
        "n_campaign_offer_rows_not_training_eligible": int(
            (campaign & panel["is_treated"] & ~panel["is_training_eligible"]).sum()),
        "n_treated_rows_without_purchases": int((panel["is_treated"] & panel["n_transactions"].eq(0)).sum()),
        "error_labels": {str(k): int(v) for k, v in raw["error"].dropna().value_counts().items()},
        "preprocessing_decisions": [
            "Remove error rows, zero amounts and duplicates; retain refunds and large purchases.",
            "Match the analyst's v1 duplicate fingerprint: user, time, amount and merchant.",
            "Keep all categories and users on the full monthly grid.",
            "Calculate the validator ledger before cleaning, including error rows and fixed divisor 12.",
        ],
        "warnings": [
            "Exact account opening month is unavailable; use is_training_eligible for historical training.",
            "last_purchase_ts and current-month realized outcomes are label-period data, not model inputs.",
        ],
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, frame in (("transactions_clean", clean), ("panel", panel), ("organic_spend", organic)):
        frame.to_parquet(output_dir / f"{name}.parquet", index=False)
    return quality


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("hackathon_cashback"))
    parser.add_argument("--out", type=Path, default=Path("data/processed"))
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = parser.parse_args()
    report = preprocess(args.data, args.out)
    args.artifacts.mkdir(parents=True, exist_ok=True)
    (args.artifacts / "data_quality.json").write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8",
    )
    print(f"Panel: {report['n_panel_rows']:,} rows; validator budget: {report['total_budget_rub']:,.2f} RUB")


if __name__ == "__main__":
    main()
