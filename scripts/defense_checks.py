"""Measure the marginal value of segmentation and replay the final budget constraint."""

import argparse
import json
from itertools import combinations
from pathlib import Path

import pandas as pd

from src.config import ROOT, load_config, load_offer_rules
from src.economics import build_candidates, eligible_budget_base
from src.evaluation import _pilot, _score_policy, with_options
from src.forecast import predict_spend
from src.optimizer import optimize_cashback
from src.preprocessing import read_dimensions
from src.segmentation_backtest import ACTION, OBSERVATION, compare_on_common_support
from src.storage import write_json
from src.uplift import train_uplift_model, training_rows


def keys(offers):
    return [
        [int(value) for value in key]
        for key in offers[ACTION].sort_values(ACTION).itertuples(index=False, name=None)
    ]


def solve(candidates, budget, config, rules):
    offers, status = optimize_cashback(
        candidates, budget, rules["max_categories_per_client_month"], config=config
    )
    if not status["is_optimal"]:
        raise RuntimeError(status["solver_status"])
    return offers


def replay_budget(snapshot, config, rules):
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    summary = json.loads((snapshot / "budget_summary.json").read_text(encoding="utf-8"))
    if manifest["is_mock"] or summary["objective_mode"] != "profit":
        raise ValueError("Expected a real profit-optimization snapshot")
    candidates = pd.read_parquet(snapshot / "candidates.parquet")
    published = pd.read_parquet(snapshot / "recommendations.parquet")
    limit = summary["total_budget_rub"]
    # This cap covers every eligible positive-score action even before applying the slot limits.
    costs = candidates.loc[candidates.is_candidate & candidates.score_rub.gt(0), "nominal_cost_rub"]
    relaxed = max(limit * 2, float(costs.sum()))
    official = solve(candidates, limit, config, rules)
    extra = solve(candidates, relaxed, config, rules)
    if keys(official) != keys(published):
        raise ValueError("The nominal-budget replay differs from the published policy")
    return {
        "run_id": manifest["run_id"],
        "input_run_id": manifest["input_run_id"],
        "submission_sha256": manifest["files"]["submission.csv"]["sha256"],
        "official_cap_rub": limit,
        "relaxed_cap_rub": relaxed,
        "same_offers": keys(official) == keys(extra),
        "official_profit_rub": float(official.incremental_profit_rub.sum()),
        "relaxed_profit_rub": float(extra.incremental_profit_rub.sum()),
        "official_nominal_cost_rub": float(official.nominal_cost_rub.sum()),
        "relaxed_nominal_cost_rub": float(extra.nominal_cost_rub.sum()),
        "offers": keys(official),
    }


def compare_segmentations(panel, behavior, categories, ledger, config, rules):
    bank = behavior.bank_segment.astype("string")
    # Sort labels for stable IDs and put missing bank assignments in one explicit group.
    bank_ids = {label: i for i, label in enumerate(sorted(bank.dropna().unique()), start=1)}
    variants = {
        "unified": behavior.assign(segment_id=1),
        "bank": behavior.assign(segment_id=bank.map(bank_ids).fillna(0).astype("int32")),
        "behavior": behavior,
    }
    periods = config["periods"]
    start, end = periods["test_start"], periods["test_end"]
    pilot = _pilot(config, start, end)
    horizon = len(pd.period_range(start, end, freq="M"))
    quarter_months = rules["evaluation_horizon_months"]
    budget = float(eligible_budget_base(ledger, behavior, categories).sum()) * (
        quarter_months * rules["budget_share_of_organic_spend"]
    )
    fit = with_options(
        config,
        end=periods["validation_end"],
        selected_model="statistical_uplift",
        baseline_method="annual_mean",
        adjustment="cuped",
        pooling_method="count",
        alpha=15,
    )
    blocks, policies = {}, {}
    for name, segments in variants.items():
        model, _ = train_uplift_model(panel, segments, fit)
        _, forecast = predict_spend(model, None, segments, categories, dict(config, periods=pilot))
        forecast[["baseline_spend_rub", "predicted_spend_rub", "uplift_rub"]] *= (
            quarter_months / horizon
        )
        candidates = build_candidates(forecast, ledger, segments, categories, config)
        offers = solve(candidates, budget, config, rules)
        factual = training_rows(panel, segments, model.baseline.history, start, end).merge(
            panel[[*OBSERVATION, "m_c", "cashback_rub"]], on=OBSERVATION, validate="one_to_one"
        )
        factual["reward"] = factual.m_c * (factual.spend_rub - factual.x) - factual.cashback_rub
        blocks[name], metrics = _score_policy(factual, offers)
        assignments = segments[["user_id", "segment_id"]].merge(
            offers[ACTION], on="segment_id", how="inner"
        )
        policies[name] = dict(
            metrics,
            n_segments=int(segments.segment_id.nunique()),
            covered_clients=int(assignments.user_id.nunique()),
            n_assignments=len(assignments),
            n_distinct_category_rates=len(offers[["category_id", "rate_pct"]].drop_duplicates()),
            offers=keys(offers),
        )
    common = {}
    for reference, candidate in combinations(variants, 2):
        comparison = compare_on_common_support(
            blocks[candidate], blocks[reference], pd.Index(behavior.user_id)
        )
        comparison["reference_profit_rub"] = comparison.pop("behavior_profit_rub")
        comparison["delta_rub"] = comparison.pop("delta_vs_behavior_rub")
        common[f"{candidate}_minus_{reference}"] = comparison
    return {
        "train_end": fit["periods"]["train_end"],
        "evaluation_months": [start, end],
        "retrospective": True,
        "quarter_budget_rub": budget,
        "policies": policies,
        "paired": common,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("outputs/defense_checks.json"))
    args = parser.parse_args()
    config = load_config()
    rules = load_offer_rules(config)
    paths = config["paths"]
    processed = ROOT / paths["processed_data"]
    _, categories = read_dimensions(ROOT / paths["raw_data"])
    budget_replay = replay_budget(args.snapshot, config, rules)
    result = {
        "budget_replay": budget_replay,
        "segmentation": compare_segmentations(
            pd.read_parquet(processed / "panel.parquet"),
            pd.read_parquet(args.snapshot / "segments.parquet"),
            categories,
            pd.read_parquet(processed / "organic_spend.parquet"),
            config,
            rules,
        ),
    }
    write_json(args.output, result)


if __name__ == "__main__":
    main()
