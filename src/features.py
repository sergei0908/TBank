"""Customer features computed from complete months strictly before a cutoff."""
import numpy as np
import pandas as pd


def build_features(
    panel: pd.DataFrame,
    users: pd.DataFrame,
    cutoff_month: str,
    *,
    start_month: str = "2024-01",
) -> pd.DataFrame:
    """Return customer features over [start_month, cutoff_month)."""
    cutoff = pd.Period(cutoff_month, freq="M")
    months = pd.period_range(start_month, cutoff - 1, freq="M").astype(str)
    if not len(months):
        raise ValueError("feature history must contain at least one month")
    hist = panel.loc[panel["month"].isin(months)]
    if set(hist["month"].unique()) != set(months):
        raise ValueError("panel does not cover every requested historical month")

    # Banking segment is carried through for comparison, never used as an input
    # to the behavioral clustering. Its snapshot date is unknown.
    customer = users[["user_id", "segment"]].rename(columns={"segment": "bank_segment"})
    customer = customer.sort_values("user_id").set_index("user_id")
    customer["bank_segment"] = customer["bank_segment"].astype("string").str.strip().str.lower()

    totals = hist.groupby("user_id", sort=False).agg(
        total_spend_rub=("spend_rub", "sum"),
        refunds=("refund_rub", "sum"),
        n_transactions=("n_transactions", "sum"),
        online=("n_online_transactions", "sum"),
        last_purchase=("last_purchase_ts", "max"),
    )
    monthly = hist.groupby(["user_id", "month"])["spend_rub"].sum().unstack()
    by_category = hist.groupby(["user_id", "category_id"])["spend_rub"].sum().unstack()
    shares = by_category.div(by_category.sum(axis=1).replace(0, np.nan), axis=0).fillna(0)
    entropy = -(shares * np.log(shares.where(shares.gt(0)))).sum(axis=1)
    feature = customer.join(totals)
    feature["has_transaction_history"] = feature["n_transactions"].gt(0)
    feature["avg_monthly_spend_rub"] = feature["total_spend_rub"] / len(months)
    feature["avg_transaction_rub"] = (feature["total_spend_rub"]
                                      .div(feature["n_transactions"].replace(0, np.nan)).fillna(0.0))
    feature["n_active_months"] = monthly.gt(0).sum(axis=1)
    feature["n_active_categories"] = by_category.gt(0).sum(axis=1)
    feature["spend_std_rub"] = monthly.std(axis=1, ddof=0)
    feature["online_share"] = feature["online"].div(feature["n_transactions"].replace(0, np.nan))
    feature["refund_share"] = feature["refunds"].div(feature["total_spend_rub"].replace(0, np.nan))
    feature["category_entropy"] = entropy
    feature["recency_days"] = (cutoff.start_time - feature["last_purchase"].dt.normalize()).dt.days
    feature["recency_days"] = feature["recency_days"].astype("Int32")
    feature = feature.astype({
        "n_transactions": "int32", "n_active_months": "int32", "n_active_categories": "int32",
    })
    shares.columns = [f"category_{col}_share" for col in shares.columns]
    return feature.drop(columns=["refunds", "online", "last_purchase"]).join(shares).reset_index()
