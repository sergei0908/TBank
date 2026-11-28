"""Fixed-origin model selection and historical policy evaluation."""

from dataclasses import replace

import numpy as np
import pandas as pd

from .baseline import BASELINE, BASELINE_VARIANTS, TARGET, fit_baseline
from .economics import build_candidates, eligible_budget_base
from .forecast import HEAVY_TAIL_CATEGORY_ID, iter_user_predictions, predict_spend
from .optimizer import optimize_cashback
from .schemas import UNCERTAINTY
from .segmentation_backtest import KEY, OBSERVATION, _monthly_overlap, compare_on_common_support
from .uplift import (
    ACTION,
    LAYER,
    MODELS,
    POOL,
    STRATUM,
    fit_response,
    matched_cells,
    response_inputs,
    train_uplift_model,
    training_rows,
)

PREDICTED = "predicted_spend_rub"
UPLIFT = "uplift_rub"
POLICY_METHOD = "activity-layer matched reward with monthly overlap and paired client bootstrap"


def with_options(config, *, end=None, **options):
    periods = dict(config["periods"])
    if end is not None:
        periods["train_end"] = end
    return dict(config, periods=periods, ml=dict(config.get("ml", {}), **options))


def regression_metrics(actual, predicted):
    errors = predicted - actual
    return {
        "rows": len(actual),
        "mae_rub": float(errors.abs().mean()) if len(errors) else None,
        "rmse_rub": float(np.sqrt(errors.pow(2).mean())) if len(errors) else None,
        "wape_pct": float(100 * errors.abs().sum() / actual.sum()) if actual.sum() else None,
        "bias_rub": float(errors.mean()) if len(errors) else None,
    }


def calibration(predictions, theta):
    cells = matched_cells(predictions, theta)
    observed = (
        predictions.loc[predictions.rate_pct.gt(0)]
        .groupby([*STRATUM, "rate_pct"])
        .agg(
            modeled=(UPLIFT, "mean"),
            supported=("is_supported", "all"),
        )
    )
    cells = cells.join(observed, on=[*STRATUM, "rate_pct"], validate="many_to_one")
    cells["error"] = cells.modeled - cells.adjusted
    cells["absolute_error"] = cells.error.abs()
    return cells


def _calibration_summary(cells):
    weight = cells.n_t
    if cells.empty:
        return {"strata": 0, "matched_treated": 0, "mae_rub": None, "bias_rub": None}
    return {
        "strata": len(cells),
        "matched_treated": int(weight.sum()),
        "mae_rub": float(np.average(cells.absolute_error, weights=weight)),
        "bias_rub": float(np.average(cells.error, weights=weight)),
    }


def evaluate_predictions(rows, theta, *, detail=True):
    cells = calibration(rows, theta)
    control = rows.loc[rows.rate_pct.eq(0)]
    treated = rows.loc[rows.rate_pct.gt(0)]
    result = regression_metrics(rows[TARGET], rows[PREDICTED])
    result.update(
        control=regression_metrics(control[TARGET], control[PREDICTED]),
        treated=regression_metrics(treated[TARGET], treated[PREDICTED]),
        uplift_calibration_error_rub=_calibration_summary(cells)["mae_rub"],
        support_coverage=float(treated.is_supported.mean()) if len(treated) else None,
    )
    if detail:
        result["calibration"] = {
            "all": _calibration_summary(cells),
            "supported": _calibration_summary(cells.loc[cells.supported]),
            "by_segment_category_rate": [
                dict(
                    zip(KEY + ["rate_pct"], map(int, key), strict=True),
                    **_calibration_summary(block),
                )
                for key, block in cells.groupby([*KEY, "rate_pct"])
            ],
            **{
                f"by_{column}": {
                    str(key): _calibration_summary(block) for key, block in cells.groupby(column)
                }
                for column in [*KEY, "rate_pct"]
            },
        }
    return result


def _score_policy(history, offers):
    selected = history.merge(
        offers[[*KEY, "rate_pct"]].rename(columns={"rate_pct": "policy_rate"}),
        on=KEY,
        how="inner",
        validate="many_to_one",
    ).assign(score=np.nan)
    selected["match"] = selected.rate_pct.eq(selected.policy_rate)
    selected["untreated"] = selected.rate_pct.eq(0)
    monthly, _ = _monthly_overlap(selected, sorted(history.month.unique()))
    selected = selected.join(monthly.rename("selected_month"), on=[*KEY, "month"])
    if not selected.empty:
        strata = [*KEY, "month", "activity_2024"]
        selected["reward_t"] = selected.reward.where(selected["match"])
        selected["reward_c"] = selected.reward.where(selected["untreated"])
        groups = selected.groupby(strata)
        moments = groups[["reward_t", "reward_c"]].transform("mean")
        counts = groups[["match", "untreated"]].transform("sum")
        eligible = selected.selected_month & counts["match"].ge(3) & counts.untreated.ge(3)
        selected["base_t"] = selected.x.where(selected["match"])
        selected["base_c"] = selected.x.where(selected["untreated"])
        base_means = selected.groupby(strata)[["base_t", "base_c"]].transform("mean")
        base_vars = selected.groupby(strata)[["base_t", "base_c"]].transform("var")
        gap = (base_means.base_t - base_means.base_c).abs()
        scale = np.sqrt((base_vars.base_t + base_vars.base_c) / 2)
        eligible &= gap.le(0.25 * scale)
        size = groups.reward.transform("size")
        treated = (selected.reward_t - moments.reward_t) * size / counts["match"].replace(0, np.nan)
        control = (
            (selected.reward_c - moments.reward_c) * size / counts.untreated.replace(0, np.nan)
        )
        selected["score"] = (
            moments.reward_t - moments.reward_c + treated.fillna(0) - control.fillna(0)
        ).where(eligible)
    coverage = float(selected.score.notna().mean()) if len(selected) else 1.0
    return selected[[*OBSERVATION, "score"]], {
        "offer_count": len(offers),
        "nominal_cost_rub": float(offers.nominal_cost_rub.sum()),
        "coverage": coverage,
        "intended_rows": len(selected),
        "supported_rows": int(selected.score.notna().sum()),
        "profit_rub": float(selected.score.sum()) if coverage > 0 else None,
    }


def evaluate_policies(models, pilot, factual, segments, categories, ledger, config, rules):
    """Use the BE optimizer for all policies under one nominal quarter budget."""
    horizon = len(pd.period_range(pilot["forecast_start"], pilot["forecast_end"], freq="M"))
    budget = float(eligible_budget_base(ledger, segments, categories).sum()) * (
        rules["evaluation_horizon_months"] * rules["budget_share_of_organic_spend"]
    )
    pilot_config = dict(config, periods=pilot)
    policies = {}
    for model in models:
        _, forecast = predict_spend(model, None, segments, categories, pilot_config)
        for name in (BASELINE, PREDICTED, UPLIFT):
            forecast[name] *= rules["evaluation_horizon_months"] / horizon
        candidates = build_candidates(forecast, ledger, segments, categories, config)
        policies[model.name] = candidates
    candidates = next(iter(policies.values()))
    popularity = candidates.loc[
        candidates.rate_pct.eq(min(rules["rate_grid_pct"]))
        & candidates.category_id.ne(HEAVY_TAIL_CATEGORY_ID)
    ].copy()
    policies["popularity_policy"] = popularity.assign(
        is_candidate=popularity.nominal_cost_rub.gt(0),
        score_rub=popularity.nominal_cost_rub,
    )
    policies["no_cashback"] = candidates.iloc[:0]
    blocks = {}
    report = {"budget_rub": budget}
    for name, candidates in policies.items():
        offers = (
            candidates
            if candidates.empty
            else optimize_cashback(
                candidates, budget, rules["max_categories_per_client_month"], config=config
            )[0]
        )
        blocks[name], report[name] = _score_policy(factual, offers)
    roster = pd.Index(segments.user_id)
    report["vs_no_cashback"] = {
        name: compare_on_common_support(block, blocks["no_cashback"], roster)
        for name, block in blocks.items()
        if name != "no_cashback"
    }
    report["catboost_vs_statistical"] = compare_on_common_support(
        blocks["catboost_s_learner"], blocks["statistical_uplift"], roster
    )
    report["vs_popularity"] = {
        name: compare_on_common_support(blocks[name], blocks["popularity_policy"], roster)
        for name in MODELS
    }
    return report


def _evaluation_window(panel, segments, model, start, end):
    return training_rows(panel, segments, model.baseline.history, start, end)


def _pilot(config, start, end):
    return dict(
        config["periods"],
        forecast_start=start,
        forecast_end=end,
        history_end_exclusive=f"{start}-01",
    )


def _backtest_frame(pred):
    return (
        pred.rename(
            columns={
                "rate_pct": "actual_rate_pct",
                TARGET: "actual_spend_rub",
                BASELINE: "predicted_baseline_spend_rub",
                UPLIFT: "predicted_uplift_rub",
            }
        )[
            [
                "model_name",
                *OBSERVATION,
                "segment_id",
                "actual_rate_pct",
                "actual_spend_rub",
                PREDICTED,
                "predicted_baseline_spend_rub",
                "predicted_uplift_rub",
                "is_supported",
            ]
        ]
        .assign(propensity=np.nan)
        .astype(
            {
                "model_name": "string",
                "month": "string",
                "user_id": "int32",
                "segment_id": "int32",
                "category_id": "int32",
                "actual_rate_pct": "int16",
            }
        )
    )


def compare_models(panel, segments, categories, ledger, config, rules):
    periods = config["periods"]
    stat, fit_meta = train_uplift_model(
        panel, segments, with_options(config, selected_model="statistical_uplift")
    )
    history = stat.baseline.history
    train = _evaluation_window(panel, segments, stat, periods["train_start"], periods["train_end"])
    validation = _evaluation_window(
        panel,
        segments,
        stat,
        periods["validation_start"],
        periods["validation_end"],
    )
    baseline_scores = {}
    for method in BASELINE_VARIANTS:
        baseline = fit_baseline(train, history, method)
        control = validation.loc[validation.rate_pct.eq(0)]
        baseline_scores[method] = regression_metrics(control[TARGET], baseline.predict(control))
    baseline_method = min(BASELINE_VARIANTS, key=lambda name: baseline_scores[name]["rmse_rub"])
    stat.baseline = fit_baseline(train, history, baseline_method)
    tuning = []
    inputs = response_inputs(train, stat.theta)
    for method, alpha in [
        ("count", 15),
        ("count", 50),
        ("count", 150),
        ("empirical_bayes", 0.5),
        ("empirical_bayes", 1),
        ("empirical_bayes", 2),
    ]:
        for adjustment in ("cuped", "unit"):
            response, _ = fit_response(inputs, method, alpha, adjustment)
            candidate = replace(stat, response=response)
            estimates = evaluate_predictions(
                candidate.predict(validation), stat.theta, detail=False
            )
            tuning.append(
                {
                    "pooling_method": method,
                    "alpha": alpha,
                    "adjustment": adjustment,
                    "calibration_mae_rub": estimates["uplift_calibration_error_rub"],
                    "support_coverage": estimates["support_coverage"],
                }
            )
    best = min(
        tuning,
        key=lambda option: option["calibration_mae_rub"]
        if option["calibration_mae_rub"] is not None
        else float("inf"),
    )
    options = {key: best[key] for key in ("pooling_method", "alpha", "adjustment")}
    options["baseline_method"] = baseline_method

    backtests = []
    splits = {}
    for split, start, end, train_end in [
        (
            "validation",
            periods["validation_start"],
            periods["validation_end"],
            periods["train_end"],
        ),
        ("holdout", periods["test_start"], periods["test_end"], periods["validation_end"]),
    ]:
        stat, fit = train_uplift_model(
            panel,
            segments,
            with_options(config, end=train_end, selected_model=MODELS[1], **options),
        )
        cb, _ = train_uplift_model(
            panel,
            segments,
            with_options(config, end=train_end, selected_model=MODELS[2], **options),
        )
        models = [replace(stat, name=MODELS[0]), stat, cb]
        observed = _evaluation_window(panel, segments, stat, start, end)
        scores = {}
        for model in models:
            predicted = model.predict(observed)
            scores[model.name] = evaluate_predictions(predicted, stat.theta)
            backtests.append(_backtest_frame(predicted))
        rates = panel[["category_id", "m_c"]].drop_duplicates()
        rewards = panel[[*OBSERVATION, "cashback_rub"]]
        observed = observed.merge(rates, on="category_id", validate="many_to_one").merge(
            rewards,
            on=OBSERVATION,
            validate="one_to_one",
        )
        factual = observed.assign(
            reward=observed.m_c * (observed[TARGET] - observed.x) - observed.cashback_rub
        )
        policy = evaluate_policies(
            models,
            _pilot(config, start, end),
            factual,
            segments,
            categories,
            ledger,
            config,
            rules,
        )
        splits[split] = {
            "fit": fit,
            "models": scores,
            "policies": policy,
            "train_balance": stat.diagnostics[LARGE_DIAGNOSTICS].to_dict(orient="records"),
        }

    july = splits["validation"]
    common = july["policies"]["catboost_vs_statistical"]
    policy_interval = common["paired_95_ci_rub"]
    cb_error = july["models"][MODELS[2]]["uplift_calibration_error_rub"]
    stat_error = july["models"][MODELS[1]]["uplift_calibration_error_rub"]
    supported_improvement = (
        cb_error is not None
        and stat_error is not None
        and cb_error <= stat_error
        and common["coverage"] >= 0.90
        and policy_interval is not None
        and policy_interval[0] > 0
    )
    selected = MODELS[2] if supported_improvement else MODELS[1]
    report = dict(
        selected_model=selected,
        selection_reason=(
            "CatBoost improved July calibration and paired policy value on common support."
            if supported_improvement
            else "July did not establish a CatBoost advantage in both calibration and policy value."
        ),
        tuning_fit=fit_meta,
        baseline_validation=baseline_scores,
        pooling_validation=tuning,
        selected_parameters=options,
        **splits,
    )
    return selected, options, report, pd.concat(backtests, ignore_index=True)


LARGE_DIAGNOSTICS = [
    *KEY,
    "rate_pct",
    "activity_2024",
    "n_treated_clients",
    "n_control_clients",
    "overlap_months",
    "baseline_smd",
    "raw_contrast",
    "unit_contrast",
    "final_supported",
]


def _bootstrap_contrasts(train, model, adjustment, draws, seed):
    """Refit matched means in each draw using shared client multiplicities across arms."""
    cells = matched_cells(train, model.theta)
    arms = [*STRATUM, "rate_pct"]
    arm_index = pd.MultiIndex.from_frame(train[arms])
    arms_codes, unique_arms = arm_index.factorize(sort=True)
    clients, unique_clients = pd.factorize(train.user_id, sort=True)
    treated = unique_arms.get_indexer(pd.MultiIndex.from_frame(cells[arms]))
    control = unique_arms.get_indexer(pd.MultiIndex.from_frame(cells[arms].assign(rate_pct=0)))
    theta = 1.0 if adjustment == "unit" else train.category_id.map(model.theta).fillna(0.0)
    outcome = (train[TARGET] - train.x * theta).to_numpy()
    rng = np.random.default_rng(seed)
    n_clients = len(unique_clients)
    estimates = np.empty((len(cells), draws))
    weights = np.empty_like(estimates)
    for i in range(draws):
        multiplicity = np.bincount(rng.integers(n_clients, size=n_clients), minlength=n_clients)
        obs_weights = multiplicity[clients]
        counts = np.bincount(arms_codes, weights=obs_weights, minlength=len(unique_arms))
        sums = np.bincount(arms_codes, weights=obs_weights * outcome, minlength=len(unique_arms))
        average = sums / np.where(counts == 0, np.nan, counts)
        means = average[treated] - average[control]
        weights[:, i] = np.where(np.isfinite(means), counts[treated], 0)
        estimates[:, i] = np.nan_to_num(means) * weights[:, i]

    def aggregate(keys):
        groups = cells.groupby(keys).indices
        return {
            key: estimates[idx].sum(axis=0)
            / np.where(weights[idx].sum(axis=0) > 0, weights[idx].sum(axis=0), np.nan)
            for key, idx in groups.items()
        }

    return aggregate(LAYER), aggregate(POOL)


def bootstrap_quarter(panel, model, segments, categories, config, rules, quarter, draws):
    """Conditional client bootstrap for the statistical quarterly contrasts."""
    supported = quarter.loc[quarter.rate_pct.gt(0) & quarter.is_supported, ACTION]
    if model.name != MODELS[1] or draws < 2 or supported.empty:
        return quarter
    periods = config["periods"]
    train = training_rows(
        panel, segments, model.baseline.history, periods["train_start"], periods["train_end"]
    )
    local, pool = _bootstrap_contrasts(
        train,
        model,
        config["ml"]["adjustment"],
        draws,
        config["project"]["random_state"],
    )
    response = model.response.loc[model.response.is_supported].merge(
        supported, on=ACTION, validate="many_to_one"
    )
    cold = segments.groupby("segment_id").is_cold_start.all()
    curves = {}
    for row in response.itertuples(index=False):
        layer = tuple(getattr(row, col) for col in LAYER)
        parent = (row.category_id, row.rate_pct, row.activity_2024, bool(cold[row.segment_id]))
        if row.local_weight == 1.0:
            effect = local[layer]
        elif row.local_weight == 0.0:
            effect = pool[parent]
        else:
            effect = row.local_weight * local[layer] + (1 - row.local_weight) * pool[parent]
        curves[layer] = effect
    values = {key: np.zeros(draws) for key in supported.itertuples(index=False, name=None)}
    for batch in iter_user_predictions(
        model, None, segments, categories, config, rules=rules, batch_size=256
    ):
        target = (
            batch[["user_id", "category_id", "rate_pct", BASELINE]]
            .merge(segments[["user_id", "segment_id"]], on="user_id", validate="many_to_one")
            .merge(supported, on=ACTION, validate="many_to_one")
            .join(model.baseline.history.annual, on=["user_id", "category_id"])
            .assign(activity_2024=lambda rows: rows.x.gt(0))
        )
        for key, block in target.groupby(LAYER):
            # Baseline-only clients have deterministic zero incremental spend in each draw.
            if key not in curves:
                continue
            values[key[:-1]] += np.maximum(
                -block[BASELINE].to_numpy()[:, None],
                curves[key][None, :],
            ).sum(axis=0)
    for idx, key in quarter[ACTION].iterrows():
        if tuple(key) not in values:
            continue
        distribution = values[tuple(key)]
        finite = distribution[np.isfinite(distribution)]
        if len(finite) >= 0.95 * draws:
            quarter.loc[idx, UNCERTAINTY] = [
                finite.std(ddof=1),
                *np.quantile(finite, [0.025, 0.975]),
            ]
    return quarter
