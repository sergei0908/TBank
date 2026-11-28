"""Compare segmentations on a fixed, budget-constrained historical cashback policy."""

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csr_matrix

from .preprocessing import read_dimensions

KEY = ["segment_id", "category_id"]
ACTION = [*KEY, "rate_pct"]
MIN_TRAIN = 20
MIN_CHILD = 60
SHRINKAGE = 40
MIN_EVAL_TREATED = 5
MIN_EVAL_COVERAGE = 0.90
SEED = 42
TRAIN_END = "2025-06"
VALIDATION_MONTH = "2025-07"
TEST_MONTHS = ("2025-08", "2025-09")


@dataclass(frozen=True)
class Policy:
    offers: pd.DataFrame
    controls: pd.Series


def segment_variants(behavior: pd.DataFrame, category: pd.DataFrame) -> dict:
    """Try one categorical split at a time within the behavioral baseline."""
    joined = behavior.merge(
        category[["user_id", "segment_id", "segment_name"]].rename(
            columns={"segment_id": "category_segment", "segment_name": "category_name"}
        ),
        on="user_id",
        validate="one_to_one",
    )
    if len(joined) != len(behavior) or len(joined) != len(category):
        raise ValueError("Segmentations must cover the same users")
    variants = {"behavior": behavior, "category": category}
    next_id = int(behavior["segment_id"].max()) + 1
    for parent, group in joined.loc[~joined["is_cold_start"]].groupby("segment_id"):
        for branch, subset in group.loc[group["category_segment"].gt(0)].groupby(
            "category_segment"
        ):
            if min(len(subset), len(group) - len(subset)) < MIN_CHILD:
                continue
            cut = behavior.copy()
            mask = cut["user_id"].isin(subset["user_id"])
            cut.loc[mask, "segment_id"] = next_id
            cut.loc[mask, "segment_name"] = subset["category_name"].iloc[0]
            variants[f"hybrid_b{parent}_c{branch}"] = cut
    return variants


def prepare_history(panel: pd.DataFrame) -> pd.DataFrame:
    """Build a fixed 2024 prognostic adjustment and historical bank reward."""
    panel = panel.loc[panel["eligible"]].copy()
    base = panel.loc[panel["month"].lt("2025-01")].copy()
    keys = ["user_id", "category_id"]
    annual = base.groupby(keys)["spend_rub"].mean()
    base["calendar_month"] = base["month"].str[-2:]
    seasonal = base.set_index([*keys, "calendar_month"])["spend_rub"]
    history = panel.loc[
        panel["month"].between("2025-01", TEST_MONTHS[-1]) & panel["is_training_eligible"]
    ].copy()
    history["calendar_month"] = history["month"].str[-2:]
    history = history.join(annual.rename("annual"), on=keys, validate="many_to_one")
    history = history.join(
        seasonal.rename("seasonal"), on=[*keys, "calendar_month"], validate="many_to_one"
    )
    if history[["annual", "seasonal"]].isna().any().any():
        raise ValueError("Expected full 2024 history for every client and category")
    history["reward"] = (
        history["m_c"] * (history["spend_rub"] - 0.5 * (history["annual"] + history["seasonal"]))
        - history["cashback_rub"]
    )
    return history[["user_id", "month", "category_id", "rate_pct", "reward"]]


def choose_offers(candidates: pd.DataFrame, budget: float, cap: int) -> pd.DataFrame:
    """Exact offline replay with the same cap and quarter-normalized budget for every variant."""
    candidates = candidates.loc[candidates["monthly_profit_rub"].gt(0)].reset_index(drop=True)
    if candidates.empty:
        return candidates
    segment = pd.factorize(candidates["segment_id"], sort=True)[0]
    category = pd.factorize(pd.MultiIndex.from_frame(candidates[KEY]), sort=True)[0]
    n = len(candidates)
    n_segments = int(segment.max()) + 1
    n_constraints = n_segments + int(category.max()) + 2
    rows = np.concatenate([segment, n_segments + category, np.full(n, n_constraints - 1)])
    weights = np.r_[np.ones(2 * n), candidates["nominal_cost_rub"].to_numpy()]
    matrix = csr_matrix((weights, (rows, np.tile(np.arange(n), 3))), shape=(n_constraints, n))
    limit = np.r_[np.full(n_segments, cap), np.ones(n_constraints - n_segments - 1), budget]
    result = milp(
        -candidates["monthly_profit_rub"].to_numpy(),
        integrality=np.ones(n),
        bounds=Bounds(0, 1),
        constraints=LinearConstraint(matrix, -np.inf, limit),
        options={"mip_rel_gap": 0.0},
    )
    if not result.success:
        raise RuntimeError(f"Offline policy solver failed: {result.message}")
    chosen = candidates.loc[result.x > 0.5].reset_index(drop=True)
    if (
        chosen["nominal_cost_rub"].sum() > budget * (1 + 1e-9)
        or chosen.duplicated(KEY).any()
        or chosen.groupby("segment_id").size().gt(cap).any()
    ):
        raise RuntimeError("Chosen policy violates a hard constraint")
    return chosen


def _contrasts(train: pd.DataFrame, key: list[str]) -> pd.DataFrame:
    controls = train.loc[train["rate_pct"].eq(0)].groupby([*key, "month"])["reward"].mean()
    treated = (
        train.loc[train["rate_pct"].gt(0)]
        .join(controls.rename("untreated"), on=[*key, "month"])
        .dropna(subset=["untreated"])
    )
    return (
        treated.assign(contrast=treated["reward"] - treated["untreated"])
        .groupby([*key, "rate_pct"])["contrast"]
        .agg(["mean", "size"])
    )


def fit_policy(
    train: pd.DataFrame,
    segments: pd.DataFrame,
    ledger: pd.DataFrame,
    rules: dict,
    budget: float,
) -> Policy:
    member_counts = segments.groupby("segment_id").size().rename("n_clients")
    pooled = _contrasts(train, ["category_id"])["mean"].rename("category_effect")
    local = (
        _contrasts(train, KEY)
        .loc[lambda rows: rows["size"].ge(MIN_TRAIN)]
        .join(pooled, on=["category_id", "rate_pct"], validate="many_to_one")
        .reset_index()
    )
    local["increment_rub"] = (
        local["size"] * local["mean"] + SHRINKAGE * local["category_effect"]
    ) / (local["size"] + SHRINKAGE)
    local = local.rename(columns={"size": "n_train_treated"}).drop(
        columns=["mean", "category_effect"]
    )
    budget_ledger = ledger.merge(
        segments[["user_id", "segment_id"]], on="user_id", validate="many_to_one"
    )
    nominal_base = budget_ledger.groupby(KEY)["organic_monthly_spend_validator_rub"].sum()
    local = local.join(nominal_base.rename("base"), on=KEY, validate="many_to_one")
    local = local.join(member_counts, on="segment_id", validate="many_to_one")
    local["nominal_cost_rub"] = (
        local["base"] * local["rate_pct"] * rules["evaluation_horizon_months"] / 100
    )
    local["monthly_profit_rub"] = local["increment_rub"] * local["n_clients"]
    control = train.loc[train["rate_pct"].eq(0)].groupby(KEY)["reward"].mean()
    return Policy(
        choose_offers(local.drop(columns="base"), budget, rules["max_categories_per_client_month"]),
        control,
    )


def evaluate_policy(
    holdout: pd.DataFrame,
    policy: Policy,
    user_ids: pd.Index,
) -> tuple[dict, pd.Series]:
    """Marginal category DR estimate with held-out category/month arm frequencies."""
    month_rates = holdout.groupby(["month", "category_id", "rate_pct"]).size()
    total = month_rates.groupby(level=["month", "category_id"]).transform("sum")
    propensities = (month_rates / total).rename("propensity")
    selected = holdout.merge(
        policy.offers[[*ACTION, "increment_rub"]].rename(columns={"rate_pct": "policy_rate"}),
        on=KEY,
        how="inner",
        validate="many_to_one",
    )
    increments = pd.Series(0.0, index=user_ids)
    stats = {
        "offer_count": len(policy.offers),
        "nominal_budget_rub": float(policy.offers["nominal_cost_rub"].sum()),
        "predicted_monthly_profit_rub": float(policy.offers["monthly_profit_rub"].sum()),
        "intended_hist_rows": len(selected),
        "supported_hist_rows": 0,
        "matched_treated_rows": 0,
        "match_ess": 0.0,
        "coverage": 0.0,
        "profit_rub": None,
    }
    if selected.empty:
        stats.update(coverage=1.0, profit_rub=0.0)
        return stats, increments
    selected = selected.assign(
        match=selected["rate_pct"].eq(selected["policy_rate"]), untreated=selected["rate_pct"].eq(0)
    )
    support = selected.groupby(KEY)[["match", "untreated"]].sum()
    supported_keys = support.index[
        support["match"].ge(MIN_EVAL_TREATED) & support["untreated"].ge(20)
    ]
    selected = (
        selected.set_index(KEY).loc[lambda rows: rows.index.isin(supported_keys)].reset_index()
    )
    if selected.empty:
        return stats, increments
    month_key = ["month", "category_id"]
    selected = selected.join(propensities, on=[*month_key, "rate_pct"])
    selected = selected.join(policy.controls.rename("q0"), on=KEY)
    treated_weights = selected.loc[selected["match"], "propensity"].rdiv(1)
    correction = np.where(
        selected["match"],
        (selected["reward"] - selected["q0"] - selected["increment_rub"]) / selected["propensity"],
        0,
    )
    correction -= np.where(
        selected["untreated"], (selected["reward"] - selected["q0"]) / selected["propensity"], 0
    )
    scores = (
        selected.assign(score=selected["increment_rub"] + correction)
        .groupby("user_id")["score"]
        .sum()
    )
    increments.loc[scores.index] = scores
    stats.update(
        supported_hist_rows=len(selected),
        matched_treated_rows=len(treated_weights),
        match_ess=float(treated_weights.sum() ** 2 / treated_weights.pow(2).sum()),
        coverage=len(selected) / stats["intended_hist_rows"],
        profit_rub=float(increments.sum()),
    )
    return stats, increments


def paired_ci(left: pd.Series, right: pd.Series) -> tuple[float, list[float]]:
    delta = (left - right).to_numpy()
    random = np.random.default_rng(SEED)
    draws = random.choice(delta, size=(2000, len(delta)), replace=True).sum(axis=1)
    return float(delta.sum()), [float(value) for value in np.quantile(draws, [0.025, 0.975])]


def run_backtest(
    history: pd.DataFrame,
    variants: dict,
    ledger: pd.DataFrame,
    rules: dict,
    output: Path,
) -> dict:
    """Freeze the July winner before the August/September comparison."""
    budget = float(
        ledger["organic_monthly_spend_validator_rub"].sum()
        * rules["evaluation_horizon_months"]
        * rules["budget_share_of_organic_spend"]
    )
    users = pd.Index(variants["behavior"]["user_id"], name="user_id")
    validation = {}
    for name, segments in variants.items():
        data = history.merge(
            segments[["user_id", "segment_id"]], on="user_id", validate="many_to_one"
        )
        train = data.loc[data["month"].le(TRAIN_END)]
        policy = fit_policy(train, segments, ledger, rules, budget)
        stats, _ = evaluate_policy(data.loc[data["month"].eq(VALIDATION_MONTH)], policy, users)
        validation[name] = stats

    def july_score(name: str) -> float:
        stats = validation[name]
        if stats["coverage"] < MIN_EVAL_COVERAGE or stats["profit_rub"] is None:
            return -np.inf
        return stats["profit_rub"]

    hybrid_options = sorted(name for name in variants if name.startswith("hybrid_"))
    supported_hybrids = [name for name in hybrid_options if np.isfinite(july_score(name))]
    best_hybrid = max(supported_hybrids, key=july_score) if supported_hybrids else None
    # Keep the most supported July hybrid for diagnosis when none qualifies.
    diagnostic_hybrid = best_hybrid or (
        max(hybrid_options, key=lambda name: validation[name]["coverage"])
        if hybrid_options
        else None
    )
    shortlist = ["behavior", "category"] + ([best_hybrid] if best_hybrid else [])
    finalist = max(shortlist, key=july_score)
    finalists = list(
        dict.fromkeys(["behavior", "category"] + ([diagnostic_hybrid] if diagnostic_hybrid else []))
    )
    test, client_scores = {}, {}
    for name in finalists:
        segments = variants[name]
        data = history.merge(
            segments[["user_id", "segment_id"]], on="user_id", validate="many_to_one"
        )
        policy = fit_policy(
            data.loc[data["month"].le(VALIDATION_MONTH)], segments, ledger, rules, budget
        )
        stats, scores = evaluate_policy(data.loc[data["month"].isin(TEST_MONTHS)], policy, users)
        test[name], client_scores[name] = stats, scores
    for name in finalists:
        if test[name]["profit_rub"] is None or test["behavior"]["profit_rub"] is None:
            continue
        change, ci = paired_ci(client_scores[name], client_scores["behavior"])
        _, profit_ci = paired_ci(client_scores[name], pd.Series(0.0, index=users))
        test[name].update(
            delta_vs_behavior_rub=change, paired_95_ci_rub=ci, profit_95_ci_rub=profit_ci
        )
    selected = "behavior"
    if (
        finalist != "behavior"
        and july_score(finalist) > max(0, july_score("behavior"))
        and test[finalist]["coverage"] >= MIN_EVAL_COVERAGE
        and test["behavior"]["coverage"] >= MIN_EVAL_COVERAGE
        and test[finalist].get("paired_95_ci_rub", [0])[0] > 0
    ):
        selected = finalist

    policy_approved = (
        july_score(selected) > 0
        and test[selected]["coverage"] >= MIN_EVAL_COVERAGE
        and test[selected].get("profit_95_ci_rub", [0])[0] > 0
    )
    result = {
        "quarter_budget_rub": budget,
        "train_through": TRAIN_END,
        "validation_month": VALIDATION_MONTH,
        "test_months": TEST_MONTHS,
        "best_july_hybrid": best_hybrid,
        "diagnostic_hybrid": diagnostic_hybrid,
        "july_contender": finalist,
        "selected_segmentation": selected,
        "policy_approved": policy_approved,
        "validation": validation,
        "test": test,
        "minimum_child_clients": MIN_CHILD,
        "minimum_train_treated": MIN_TRAIN,
        "minimum_holdout_coverage": MIN_EVAL_COVERAGE,
        "shrinkage": SHRINKAGE,
        "limitations": [
            "Historical marginal category value with actual payouts, not observed profit of the joint policy.",
            "Assignment propensities estimated as held-out category/month empirical frequencies; exact probabilities unavailable.",
            "Only actions with at least five matched treated and twenty controls in holdout are evaluated.",
            "Unsupported rows contribute no estimated value; inspect coverage before drawing comparisons.",
            "Bootstrap resamples clients with fixed fitted policies and propensities; it does not capture all design uncertainty.",
            "The diagnostic hybrid is ranked by July coverage when no hybrid meets the July gate.",
            "August and September are held out from fitting and candidate ranking; Q4 outcomes are unavailable.",
        ],
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "segmentation_backtest.json").write_text(
        json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )
    variants[selected].to_parquet(output / "segments.parquet", index=False)
    if diagnostic_hybrid:
        variants[diagnostic_hybrid].to_parquet(
            output / "tested_hybrid_segments.parquet", index=False
        )
    # Generate a research policy after scoring the frozen held-out months.
    data = history.merge(
        variants[selected][["user_id", "segment_id"]], on="user_id", validate="many_to_one"
    )
    final = fit_policy(data, variants[selected], ledger, rules, budget)
    final.offers.to_parquet(output / "research_policy.parquet", index=False)
    research_csv = (
        variants[selected][["user_id", "segment_id"]]
        .merge(
            final.offers[ACTION],
            on="segment_id",
            validate="many_to_many",
        )[["user_id", "category_id", "rate_pct"]]
        .sort_values(["user_id", "category_id"])
    )
    research_csv.to_csv(output / "research_submission.csv", sep=";", index=False)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("hackathon_cashback"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    parser.add_argument("--out", type=Path, default=Path("artifacts/segmentation_backtest"))
    args = parser.parse_args()
    rules = json.loads((args.data / "offer_rules.json").read_text(encoding="utf-8"))
    _, categories = read_dimensions(args.data)
    eligible = categories.loc[categories["eligible"], "category_id"]
    panel = pd.read_parquet(
        args.processed / "panel.parquet",
        columns=[
            "user_id",
            "category_id",
            "month",
            "eligible",
            "is_training_eligible",
            "rate_pct",
            "spend_rub",
            "cashback_rub",
            "m_c",
        ],
    )
    ledger = pd.read_parquet(args.processed / "organic_spend.parquet")
    if set(ledger.loc[ledger["eligible"], "category_id"]) != set(eligible):
        raise ValueError("Budget ledger does not match eligible category catalog")
    history = prepare_history(panel)
    rates = history.loc[history["rate_pct"].gt(0)].merge(
        categories[["category_id", "r_max_pct"]], on="category_id", validate="many_to_one"
    )
    if not (
        rates["rate_pct"].isin(rules["rate_grid_pct"]) & rates["rate_pct"].le(rates["r_max_pct"])
    ).all():
        raise ValueError("Historical treatment outside the allowed grid")
    behavior = pd.read_parquet(args.artifacts / "segments.parquet")
    category = pd.read_parquet(args.artifacts / "category_groups" / "segments.parquet")
    result = run_backtest(history, segment_variants(behavior, category), ledger, rules, args.out)
    print(
        f"July contender: {result['july_contender']}; selected segmentation: {result['selected_segmentation']}"
    )


if __name__ == "__main__":
    main()
