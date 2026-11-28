"""Diagnose the 2024 active layer using the existing segment mapping."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from .config import load_config
from .preprocessing import read_dimensions

MODEL_SPEND = "organic_monthly_spend_model_rub"
INACTIVE_SHARE_LIMIT = 0.25
PAIR = ["user_id", "category_id"]
OUTPUT_COLUMNS = [
    "segment_id",
    "category_id",
    "n_clients",
    "n_active_2024",
    "share_inactive",
    "organic_spend_share",
]


def build_segment_category_activity(
    segments: pd.DataFrame,
    organic_spend: pd.DataFrame,
    eligible_categories: pd.Index,
) -> pd.DataFrame:
    """Summarize positive cleaned base spend for every eligible segment/category pair."""
    roster = segments[["user_id", "segment_id"]]
    if (
        roster.empty
        or roster.isna().any().any()
        or not roster["user_id"].is_unique
        or eligible_categories.empty
        or not eligible_categories.is_unique
        or eligible_categories.hasnans
    ):
        raise ValueError("Expected unique, nonempty user and eligible category keys")
    base = organic_spend.loc[
        organic_spend["category_id"].isin(eligible_categories),
        [*PAIR, MODEL_SPEND],
    ]
    if (
        base[PAIR].isna().any().any()
        or base.duplicated(PAIR).any()
        or len(base) != len(roster) * len(eligible_categories)
        or not base["user_id"].isin(roster["user_id"]).all()
    ):
        raise ValueError("Organic spend must cover every user × eligible category exactly once")
    amounts = base[MODEL_SPEND].to_numpy(dtype=float, na_value=np.nan)
    if not np.isfinite(amounts).all() or (amounts < 0).any():
        raise ValueError("Model organic spend must be finite and nonnegative")

    members = base.assign(is_active=base[MODEL_SPEND].gt(0)).merge(
        roster,
        on="user_id",
        validate="many_to_one",
    )
    rows = members.groupby(["segment_id", "category_id"], as_index=False).agg(
        n_clients=("user_id", "size"),
        n_active_2024=("is_active", "sum"),
        spend=(MODEL_SPEND, "sum"),
    )
    rows["share_inactive"] = 1.0 - rows["n_active_2024"] / rows["n_clients"]
    segment_spend = rows.groupby("segment_id")["spend"].transform("sum")
    rows["organic_spend_share"] = (
        rows["spend"].div(segment_spend.where(segment_spend.gt(0))).fillna(0.0)
    )
    ints = {name: "int32" for name in OUTPUT_COLUMNS[:4]}
    return rows[OUTPUT_COLUMNS].astype(ints)


def exceeds_inactive_share_limit(activity: pd.DataFrame) -> pd.Series:
    """Match the ML2 activity gate; exactly 25% still passes."""
    return activity["share_inactive"].gt(INACTIVE_SHARE_LIMIT)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("configs/config.yaml"))
    parser.add_argument("--segments", type=Path)
    parser.add_argument("--organic-spend", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    paths = load_config(args.config)["paths"]
    artifacts = Path(paths["artifacts"])
    segments = args.segments or artifacts / "segments.parquet"
    organic_spend = args.organic_spend or Path(paths["processed_data"]) / "organic_spend.parquet"
    output = args.out or artifacts / "segment_category_activity.parquet"
    if output.resolve() in {segments.resolve(), organic_spend.resolve()}:
        parser.error("Output must differ from both input Parquet paths")

    _, categories = read_dimensions(Path(paths["raw_data"]))
    eligible = pd.Index(categories.loc[categories["eligible"], "category_id"])
    activity = build_segment_category_activity(
        pd.read_parquet(segments, columns=["user_id", "segment_id"]),
        pd.read_parquet(organic_spend, columns=[*PAIR, MODEL_SPEND]),
        eligible,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    activity.to_parquet(output, index=False)
    blocked = activity.loc[exceeds_inactive_share_limit(activity)]
    print(f"{len(activity)} segment/category pairs, {len(blocked)} above the inactivity limit")
    if not blocked.empty:
        names = categories.set_index("category_id")["name"]
        print(blocked.assign(category=blocked["category_id"].map(names)).to_string(index=False))


if __name__ == "__main__":
    main()
