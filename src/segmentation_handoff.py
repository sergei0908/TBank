"""Package the behavioral segmentation and category evidence for ML2."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .category_segmentation import group_profiles, make_category_groups
from .config import load_config
from .preprocessing import read_dimensions
from .segmentation import MODEL_FILE, BehavioralSegmentModel

MIN_LOCAL_TREATED = 20
MIN_LOCAL_CONTROLS = 20
PANEL_KEY = ["user_id", "month", "category_id"]
BASELINE_ONLY = "baseline_only"


def allowed_rates(categories: pd.DataFrame, rules: dict) -> pd.DataFrame:
    """Build the category-specific subset of the official positive rate grid."""
    eligible = categories.loc[categories["eligible"], ["category_id", "r_max_pct"]]
    rates = pd.DataFrame({"rate_pct": sorted(rules["rate_grid_pct"])}, dtype="int16")
    return eligible.merge(rates, how="cross").loc[
        lambda grid: grid["rate_pct"].le(grid["r_max_pct"]), ["category_id", "rate_pct"]
    ]


def build_category_candidates(
    panel: pd.DataFrame,
    segments: pd.DataFrame,
    profiles: pd.DataFrame,
    categories: pd.DataFrame,
    rules: dict,
    start: str,
    end: str,
) -> pd.DataFrame:
    """Attach 2024 category affinity and pre-cutoff support without dropping allowed actions."""
    groups = make_category_groups(categories)
    names = {category: name for name, members in groups.items() for category in members}
    category_history = profiles.loc[profiles["category_id"].isin(names)].copy()
    category_history["category_group"] = category_history["category_id"].map(names).astype("string")
    eligible_spend = category_history.groupby("segment_id")["total_spend_2024_rub"].transform("sum")
    category_history["eligible_spend_share"] = (
        category_history["total_spend_2024_rub"].div(eligible_spend.replace(0, np.nan)).fillna(0)
    )
    portfolio_spend = category_history.groupby("category_id")["total_spend_2024_rub"].sum()
    portfolio_share = portfolio_spend.div(portfolio_spend.sum() or 1)
    category_history["share_lift_pp"] = 100 * (
        category_history["eligible_spend_share"]
        - category_history["category_id"].map(portfolio_share)
    )
    category_history = category_history.sort_values(
        ["segment_id", "eligible_spend_share", "category_id"], ascending=[True, False, True]
    )
    rank = category_history.groupby("segment_id").cumcount() + 1
    category_history["category_rank"] = rank.where(
        category_history["eligible_spend_share"].gt(0)
    ).astype("Int32")

    history = panel.loc[
        panel["month"].between(start, end)
        & panel["is_training_eligible"]
        & panel["category_id"].isin(names),
        ["user_id", "category_id", "rate_pct"],
    ].merge(segments[["user_id", "segment_id"]], on="user_id", validate="many_to_one")
    keys = ["segment_id", "category_id"]
    treated = (
        history.loc[history["rate_pct"].gt(0)]
        .groupby([*keys, "rate_pct"])["user_id"]
        .agg(n_train_treated="size", n_train_treated_users="nunique")
    )
    controls = history.loc[history["rate_pct"].eq(0)].groupby(keys).size()
    candidates = category_history[
        [
            *keys,
            "category_name",
            "category_group",
            "n_clients",
            "total_spend_2024_rub",
            "eligible_spend_share",
            "share_lift_pp",
            "category_rank",
        ]
    ].merge(allowed_rates(categories, rules), on="category_id", validate="many_to_many")
    candidates = candidates.join(treated, on=[*keys, "rate_pct"], validate="many_to_one")
    candidates = candidates.join(
        controls.rename("n_train_control"), on=keys, validate="many_to_one"
    )
    count_columns = ["n_train_treated", "n_train_treated_users", "n_train_control"]
    candidates[count_columns] = candidates[count_columns].fillna(0).astype("int32")
    candidates["has_local_support"] = candidates["n_train_treated"].ge(
        MIN_LOCAL_TREATED
    ) & candidates["n_train_control"].ge(MIN_LOCAL_CONTROLS)
    pooled = candidates.groupby(["category_id", "rate_pct"])
    candidates["n_pooled_treated"] = pooled["n_train_treated"].transform("sum")
    candidates["n_pooled_control"] = pooled["n_train_control"].transform("sum")
    pooled_support = candidates["n_pooled_treated"].ge(MIN_LOCAL_TREATED) & candidates[
        "n_pooled_control"
    ].ge(MIN_LOCAL_CONTROLS)
    candidates["support_hint"] = pd.Series(
        np.select(
            [candidates["has_local_support"], pooled_support],
            ["local", "category_rate"],
            default="insufficient",
        ),
        dtype="string",
        index=candidates.index,
    )
    return candidates.sort_values([*keys, "rate_pct"]).reset_index(drop=True)


def validate_forecasts(
    forecasts: pd.DataFrame,
    segments: pd.DataFrame,
    categories: pd.DataFrame,
    rules: dict,
    as_of: str,
) -> int:
    """Validate the real ML2 user forecast grid when the artifact becomes available."""
    user_ids = segments["user_id"]
    grid = allowed_rates(categories, rules)
    months = pd.period_range(*rules["months"]["evaluation"], freq="M").astype(str)
    key = [*PANEL_KEY, "rate_pct"]
    if forecasts[key].isna().any().any() or forecasts.duplicated(key).any():
        raise ValueError("Null or duplicate prediction key")
    allowed = pd.MultiIndex.from_frame(grid)
    requested = pd.MultiIndex.from_frame(forecasts[["category_id", "rate_pct"]])
    valid_grid = (
        forecasts["user_id"].isin(user_ids).all()
        and forecasts["month"].isin(months).all()
        and requested.isin(allowed).all()
        and len(forecasts) == len(user_ids) * len(months) * len(grid)
    )
    if not valid_grid:
        raise ValueError("Incomplete or invalid ML2 user × month × category × rate grid")
    if not forecasts["as_of"].eq(as_of).fillna(False).all():
        raise ValueError("Unexpected ML2 forecast cutoff")
    base, pred, uplift = (
        forecasts[column].to_numpy(dtype=float)
        for column in ("baseline_spend_rub", "predicted_spend_rub", "uplift_rub")
    )
    if (
        not np.isfinite(np.column_stack([base, pred, uplift])).all()
        or (base < 0).any()
        or (pred < 0).any()
        or not np.allclose(pred - base, uplift, rtol=1e-8, atol=1e-8)
    ):
        raise ValueError("Invalid ML2 spend or uplift")
    if forecasts.groupby(PANEL_KEY)["baseline_spend_rub"].nunique().gt(1).any():
        raise ValueError("Baseline differs between cashback rates")
    support = forecasts[["n_treated_observations", "n_control_observations"]]
    if (
        support.isna().any().any()
        or (support < 0).any().any()
        or not all(pd.api.types.is_integer_dtype(dtype) for dtype in support.dtypes)
    ):
        raise ValueError("Invalid ML2 support counts")
    flags = forecasts["is_supported"]
    if (
        flags.isna().any()
        or not pd.api.types.is_bool_dtype(flags)
        or forecasts[["fallback_level", "model_name"]].isna().any().any()
        or (flags & forecasts["fallback_level"].eq("unsupported")).any()
    ):
        raise ValueError("Invalid ML2 support flag or fallback")
    baseline_only = forecasts.fallback_level.eq(BASELINE_ONLY)
    if (baseline_only & (~flags | forecasts.uplift_rub.ne(0))).any():
        raise ValueError("Baseline-only fallback requires an accepted zero-uplift forecast")
    return len(forecasts)


def _summary(
    segments: pd.DataFrame,
    profiles: pd.DataFrame,
    grouped: pd.DataFrame,
    candidates: pd.DataFrame,
) -> list[dict]:
    stats = []
    for row in profiles.itertuples():
        options = candidates.loc[candidates["segment_id"].eq(row.segment_id)]
        top_categories = options.drop_duplicates("category_id").dropna(subset=["category_rank"])
        top_categories = top_categories.nsmallest(3, "category_rank")
        category_groups = grouped.loc[grouped["segment_id"].eq(row.segment_id)].nlargest(
            3, "eligible_spend_share"
        )
        stats.append(
            {
                "segment_id": row.segment_id,
                "segment_name": row.segment_name,
                "n_clients": row.n_clients,
                "client_share": row.n_clients / len(segments),
                "avg_monthly_spend_rub": row.avg_monthly_spend_rub,
                "avg_transaction_rub": row.avg_transaction_rub,
                "avg_monthly_transactions": row.avg_monthly_transactions,
                "avg_online_share": row.avg_online_share,
                "top_categories": top_categories[
                    ["category_id", "category_name", "eligible_spend_share", "share_lift_pp"]
                ].to_dict(orient="records"),
                "top_category_groups": category_groups.loc[
                    category_groups["eligible_spend_share"].gt(0),
                    ["category_group", "eligible_spend_share"],
                ].to_dict(orient="records"),
                "n_rate_candidates": len(options),
                "n_local_support_candidates": int(options["has_local_support"].sum()),
                "n_category_rate_candidates": int(
                    options["support_hint"].eq("category_rate").sum()
                ),
            }
        )
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("configs/config.yaml"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--predictions", type=Path)
    args = parser.parse_args()
    config = load_config(args.config)
    paths = {name: Path(value) for name, value in config["paths"].items()}
    processed, artifacts, raw = paths["processed_data"], paths["artifacts"], paths["raw_data"]
    output = args.out or artifacts / "runs" / "behavioral_handoff"
    periods = config["periods"]
    rules = json.loads((raw / "offer_rules.json").read_text(encoding="utf-8"))
    users, categories = read_dimensions(raw)
    segments = pd.read_parquet(artifacts / "segments.parquet")
    profiles = pd.read_parquet(artifacts / "segment_profiles.parquet")
    category_profiles = pd.read_parquet(artifacts / "segment_category_profiles.parquet")
    features = pd.read_parquet(processed / "user_features.parquet", columns=["user_id"])
    ledger = pd.read_parquet(processed / "organic_spend.parquet")
    panel = pd.read_parquet(
        processed / "panel.parquet", columns=[*PANEL_KEY, "rate_pct", "is_training_eligible"]
    )
    ids = set(users["user_id"])
    if (
        not segments["user_id"].is_unique
        or segments["segment_id"].isna().any()
        or set(segments["user_id"]) != ids
        or not features["user_id"].is_unique
        or set(features["user_id"]) != ids
        or set(panel["user_id"]) != ids
        or set(ledger["user_id"]) != ids
    ):
        raise ValueError("The ML1 input artifacts must share the complete user roster")
    segment_sizes = segments.groupby("segment_id").size()
    if (
        panel.duplicated(PANEL_KEY).any()
        or profiles["segment_id"].duplicated().any()
        or set(profiles["segment_id"]) != set(segment_sizes.index)
        or not profiles.set_index("segment_id")["n_clients"].eq(segment_sizes).all()
        or category_profiles.duplicated(["segment_id", "category_id"]).any()
        or len(category_profiles) != len(segment_sizes) * len(categories)
        or set(category_profiles["segment_id"]) != set(segment_sizes.index)
        or set(category_profiles["category_id"]) != set(categories["category_id"])
    ):
        raise ValueError("The behavior mapping and profiles are not aligned")
    candidates = build_category_candidates(
        panel,
        segments,
        category_profiles,
        categories,
        rules,
        periods["train_start"],
        periods["train_end"],
    )
    grouped = group_profiles(category_profiles, make_category_groups(categories))
    model_path = paths["models"] / MODEL_FILE
    replayed_rows = None
    if model_path.is_file():
        model = BehavioralSegmentModel.load(model_path)
        replayed = model.assign(pd.read_parquet(processed / "user_features.parquet"))
        pd.testing.assert_frame_equal(
            replayed.sort_values("user_id").reset_index(drop=True),
            segments.sort_values("user_id").reset_index(drop=True),
        )
        replayed_rows = len(replayed)
    forecast_rows = (
        validate_forecasts(
            pd.read_parquet(args.predictions),
            segments,
            categories,
            rules,
            periods["history_end_exclusive"],
        )
        if args.predictions
        else None
    )
    budget = ledger.loc[ledger["eligible"], "organic_monthly_spend_validator_rub"].sum()
    budget *= rules["budget_share_of_organic_spend"] * rules["evaluation_horizon_months"]
    report = {
        "contract_version": config["project"]["contract_version"],
        "segmentation": "behavioral",
        "history_support_start": periods["train_start"],
        "history_support_end": periods["train_end"],
        "n_clients": len(segments),
        "n_panel_rows": len(panel),
        "n_segments": len(profiles),
        "quarter_budget_rub": float(budget),
        "n_local_support_candidates": int(candidates["has_local_support"].sum()),
        "n_rate_candidates": len(candidates),
        "n_expected_ml2_forecasts": (
            len(segments)
            * len(allowed_rates(categories, rules))
            * rules["evaluation_horizon_months"]
        ),
        "n_checked_ml2_forecasts": forecast_rows,
        "n_verified_saved_model_assignments": replayed_rows,
        "min_local_treated": MIN_LOCAL_TREATED,
        "min_local_controls": MIN_LOCAL_CONTROLS,
        "segments": _summary(segments, profiles, grouped, candidates),
    }
    output.mkdir(parents=True, exist_ok=True)
    for name, frame in (
        ("segments", segments),
        ("segment_profiles", profiles),
        ("segment_category_profiles", category_profiles),
        ("segment_category_group_profiles", grouped),
        ("segment_category_candidates", candidates),
    ):
        frame.to_parquet(output / f"{name}.parquet", index=False)
    (output / "handoff_summary.json").write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"Behavior handoff: {len(segments):,} users; {len(candidates):,} segment/category/rate rows"
    )


if __name__ == "__main__":
    main()
