"""Train month- and activity-matched CUPED contrasts and an optional S-learner."""

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .baseline import BASELINE, TARGET, SeasonalNaive, fit_baseline, organic_history

SEGMENT = ["user_id", "segment_id", "is_cold_start"]
ACTION = ["segment_id", "category_id", "rate_pct"]
LAYER = [*ACTION, "activity_2024"]
POOL = ["category_id", "rate_pct", "activity_2024", "is_cold_start"]
STRATUM = ["segment_id", "category_id", "month", "activity_2024", "is_cold_start"]
TREATED, CONTROL = "n_treated_observations", "n_control_observations"
MODELS = ("seasonal_naive", "statistical_uplift", "catboost_s_learner")
MIN_CLIENTS = 30
MIN_MONTHS = 3
MIN_PER_ARM_MONTH = 3
MAX_ABS_SMD = 0.25
CAT_FEATURES = ["category_id", "segment_id", "calendar_month"]
FEATURES = [*CAT_FEATURES, "rate_pct", "x", "seasonal", "frequency", "activity_2024"]
PANEL_COLUMNS = [
    "user_id",
    "category_id",
    "month",
    TARGET,
    "rate_pct",
    "eligible",
    "is_training_eligible",
    "n_transactions",
]


def training_rows(panel, segments, history, start, end):
    """Use only the explicit whitelist, confirmed clients and eligible categories."""
    rows = panel.loc[
        panel.month.between(start, end) & panel.eligible & panel.is_training_eligible,
        ["user_id", "category_id", "month", "rate_pct", TARGET],
    ]
    result = rows.merge(segments[SEGMENT], on="user_id", validate="many_to_one")
    if len(result) != len(rows) or result.duplicated(["user_id", "category_id", "month"]).any():
        raise ValueError("History has unknown clients or duplicate observation keys")
    return history.enrich(result)


def cuped_coefficients(train):
    controls = train.loc[train.rate_pct.eq(0), [*STRATUM, "x", TARGET]]
    deviations = controls[["x", TARGET]] - controls.groupby(STRATUM)[["x", TARGET]].transform(
        "mean"
    )
    cross = deviations.x.mul(deviations[TARGET]).groupby(controls.category_id).sum()
    square = deviations.x.pow(2).groupby(controls.category_id).sum()
    return cross.div(square.where(square.gt(0))).fillna(0.0)


def matched_cells(train, theta):
    data = train.assign(
        adjusted=train[TARGET] - train.x * train.category_id.map(theta).fillna(0.0),
        unit_adjusted=train[TARGET] - train.x,
        x2=train.x.pow(2),
    )
    stats = (
        data.groupby([*STRATUM, "rate_pct"], sort=True)
        .agg(
            n=("user_id", "size"),
            adjusted=("adjusted", "mean"),
            spend=(TARGET, "mean"),
            unit=("unit_adjusted", "mean"),
            x=("x", "mean"),
            x2=("x2", "mean"),
            var=("adjusted", "var"),
        )
        .reset_index()
    )
    controls = stats.loc[stats.rate_pct.eq(0)].drop(columns="rate_pct")
    treated = stats.loc[stats.rate_pct.gt(0)]
    cells = treated.merge(controls, on=STRATUM, suffixes=("_t", "_c"), validate="many_to_one")
    cells = cells.loc[cells.n_t.ge(MIN_PER_ARM_MONTH) & cells.n_c.ge(MIN_PER_ARM_MONTH)].copy()
    for name in ["adjusted", "spend", "unit", "x"]:
        cells[name] = cells[f"{name}_t"] - cells[f"{name}_c"]
    cells["xvar"] = ((cells.x2_t - cells.x_t.pow(2) + cells.x2_c - cells.x_c.pow(2)) / 2).clip(
        lower=0
    )
    cells["variance"] = cells.var_t / cells.n_t + cells.var_c / cells.n_c
    return cells


def contrast_summary(cells, train, keys):
    members = train.groupby([*STRATUM, "rate_pct"]).user_id.agg(set).to_dict()
    summaries = []
    estimate_cols = ["adjusted", "spend", "unit", "x", "xvar"]
    for key, block in cells.groupby(keys, sort=True):
        treated_clients, control_clients = set(), set()
        for row in block[[*STRATUM, "rate_pct"]].itertuples(index=False, name=None):
            treated_clients.update(members[row])
            control_clients.update(members[(*row[:-1], 0)])
        weights = block.n_t / block.n_t.sum()
        adjusted, raw, unit, x_gap, x_var = block[estimate_cols].mul(weights, axis=0).sum()
        smd = x_gap / np.sqrt(x_var) if x_var > 0 else (0.0 if x_gap == 0 else np.nan)
        n_effective = min(len(treated_clients), len(control_clients))
        months = block.month.nunique()
        summaries.append(
            dict(
                zip(keys, key, strict=True),
                effect=adjusted,
                raw_contrast=raw,
                unit_contrast=unit,
                baseline_gap=x_gap,
                baseline_smd=smd,
                sampling_variance=float((weights.pow(2) * block.variance).sum()),
                n_treated_observations=int(block.n_t.sum()),
                n_control_observations=int(block.n_c.sum()),
                n_treated_clients=len(treated_clients),
                n_control_clients=len(control_clients),
                n_effective=n_effective,
                overlap_months=months,
                balanced=bool(np.isfinite(smd) and abs(smd) <= MAX_ABS_SMD),
            )
        )
    summary_columns = [
        "effect",
        "raw_contrast",
        "unit_contrast",
        "baseline_gap",
        "baseline_smd",
        "sampling_variance",
        TREATED,
        CONTROL,
        "n_treated_clients",
        "n_control_clients",
        "n_effective",
        "overlap_months",
        "balanced",
    ]
    result = pd.DataFrame(summaries, columns=[*keys, *summary_columns])
    result["supported"] = (
        result.n_effective.ge(MIN_CLIENTS)
        & result.overlap_months.ge(MIN_MONTHS)
        & result.balanced.astype(bool)
    )
    return result


def response_inputs(train, theta):
    cells = matched_cells(train, theta)
    local = contrast_summary(cells, train, [*LAYER, "is_cold_start"])
    pooled = contrast_summary(cells, train, POOL)
    return local.merge(pooled, on=POOL, suffixes=("", "_parent"), how="left")


def fit_response(inputs, method, alpha, adjustment):
    effect_col = {"cuped": "effect", "unit": "unit_contrast"}[adjustment]
    summary = inputs.assign(effect=inputs[effect_col], effect_parent=inputs[f"{effect_col}_parent"])
    usable_parent = summary.supported_parent.eq(True) & ~summary.is_cold_start.astype(bool)
    local_ok = summary.supported.astype(bool)
    borrowed = ~local_ok & usable_parent & summary.balanced.astype(bool)

    if method == "empirical_bayes":
        # Method-of-moments prior variance, shared across comparable local cells.
        observed = summary.loc[local_ok & usable_parent]
        differences = observed.effect - observed.effect_parent
        tau_sq = max(float((differences.pow(2) - observed.sampling_variance).mean()), 0.0)
        tau_sq = tau_sq if np.isfinite(tau_sq) else 0.0
        strength = tau_sq / alpha
        weight = strength / (strength + summary.sampling_variance.clip(lower=1e-12))
    elif method == "count":
        weight = summary.n_effective / (summary.n_effective + alpha)
    else:
        raise ValueError(f"Unknown pooling method {method}")
    weight = weight.where(usable_parent, 1.0).where(~borrowed, 0.0)
    effect = weight * summary.effect + (1 - weight) * summary.effect_parent.fillna(0.0)
    # Unit-slope adjustment is a sensitivity gate for profit-driving positive estimates.
    unit = weight * summary.unit_contrast + (1 - weight) * summary.unit_contrast_parent.fillna(0.0)
    supported = (local_ok | borrowed) & ~(effect.gt(0) & unit.le(0))
    response = summary[LAYER].assign(
        local_weight=weight,
        effect=effect.where(supported, 0.0),
        **{
            col: summary[col].where(~borrowed, summary[f"{col}_parent"])
            for col in (TREATED, CONTROL)
        },
        is_supported=supported,
        fallback_level=np.select(
            [supported & borrowed, supported],
            ["category_rate", "segment_category_rate"],
            default="unsupported",
        ),
    )
    diagnostics = summary.assign(
        final_effect=response.effect,
        final_supported=supported,
        local_weight=weight,
        blended_unit_contrast=unit,
    )
    return response, diagnostics


@dataclass
class UpliftModel:
    name: str
    baseline: SeasonalNaive
    response: pd.DataFrame
    control_counts: pd.Series
    theta: pd.Series
    diagnostics: pd.DataFrame
    learner: object = None

    def predict(self, rows: pd.DataFrame) -> pd.DataFrame:
        result = rows.join(self.response.set_index(LAYER).drop(columns="local_weight"), on=LAYER)
        is_control = result.rate_pct.eq(0)
        control_n = result.join(self.control_counts, on=ACTION[:2]).control_n.fillna(0)
        result["is_supported"] = result.is_supported.eq(True).where(~is_control, control_n.gt(0))
        result[TREATED] = result[TREATED].fillna(0).astype("int32")
        result[CONTROL] = result[CONTROL].fillna(0).where(~is_control, control_n).astype("int32")
        result["fallback_level"] = result.fallback_level.fillna("unsupported").where(
            ~is_control, "direct"
        )
        baseline = self.baseline.predict(result)
        effect = result.effect.fillna(0).to_numpy()
        if self.learner is not None:
            predictors = result[FEATURES]
            baseline = self.learner.predict(predictors.assign(rate_pct=0)).clip(min=0)
            cold_missing = result.is_cold_start & control_n.lt(20)
            baseline = np.where(cold_missing, self.baseline.predict(result), baseline)
            effect = np.where(
                result.is_supported & ~is_control, self.learner.predict(predictors) - baseline, 0
            )
        elif self.name == "seasonal_naive":
            effect = np.zeros(len(result))
        result[BASELINE] = baseline
        result["predicted_spend_rub"] = (baseline + effect).clip(min=0)
        result["uplift_rub"] = result.predicted_spend_rub - baseline
        result["model_name"] = self.name
        return result


def train_uplift_model(panel, segments, config):
    """Fit only through the configured training month. Return the model and fit metadata."""
    periods = config["periods"]
    options = config.get("ml", {})
    name = options.get("selected_model", "statistical_uplift")
    name = "statistical_uplift" if name == "auto" else name
    if name not in MODELS:
        raise ValueError(f"Unknown ML2 model {name}")
    train_end = periods["train_end"]
    if not periods["train_start"] <= train_end < periods["history_end_exclusive"][:7]:
        raise ValueError("Training months must precede the forecast cutoff")
    if periods["organic_end"] >= periods["train_start"]:
        raise ValueError("Organic training history must precede campaign training")
    history = organic_history(panel, periods["organic_start"], periods["organic_end"])
    train = training_rows(panel, segments, history, periods["train_start"], train_end)
    if train.empty:
        raise ValueError("No eligible campaign observations in the training window")
    theta = cuped_coefficients(train)
    response, diagnostics = fit_response(
        response_inputs(train, theta),
        options.get("pooling_method", "count"),
        options.get("alpha", 50.0),
        options.get("adjustment", "cuped"),
    )
    baseline = fit_baseline(train, history, options.get("baseline_method", "control_trend"))
    controls = train.loc[train.rate_pct.eq(0)].groupby(ACTION[:2]).size().rename("control_n")
    learner = None
    if name == "catboost_s_learner":
        from catboost import CatBoostRegressor

        learner = CatBoostRegressor(
            iterations=options.get("catboost_iterations", 350),
            depth=6,
            learning_rate=0.08,
            thread_count=4,
            random_seed=config["project"]["random_state"],
            verbose=False,
            allow_writing_files=False,
        )
        learner.fit(train[FEATURES], train[TARGET], cat_features=CAT_FEATURES)
    model = UpliftModel(name, baseline, response, controls, theta, diagnostics, learner)
    return model, {"train_rows": len(train), "fit_through": train_end}
