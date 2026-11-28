"""Fit ML2, backtest on historical campaigns and write a validated Decision Engine handoff."""

import argparse
import hashlib
import json
import os
import pickle
import sqlite3
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from src.config import ROOT, load_config, load_offer_rules
from src.evaluation import POLICY_METHOD, bootstrap_quarter, compare_models, with_options
from src.forecast import (
    HEAVY_TAIL_CATEGORY_ID,
    HEAVY_TAIL_REASON,
    MAX_INACTIVE_SHARE,
    finish_aggregation,
    iter_user_predictions,
    monthly_partial,
    support_metadata,
)
from src.preprocessing import read_dimensions
from src.schemas import validate_predictions
from src.storage import digest, write_json
from src.uplift import ACTION, PANEL_COLUMNS, train_uplift_model


def file_entry(path):
    return {
        "rows": pq.ParquetFile(path).metadata.num_rows if path.suffix == ".parquet" else None,
        "sha256": digest(path),
    }


def write_forecasts(path, batches, segments, model, *, support_path=None):
    partial = []
    writer = None
    try:
        for batch in batches:
            table = pa.Table.from_pandas(batch, preserve_index=False)
            if writer is None:
                writer = pq.ParquetWriter(path, table.schema, compression="zstd")
            writer.write_table(table)
            partial.append(monthly_partial(batch, segments))
    finally:
        if writer is not None:
            writer.close()
    if writer is None:
        raise ValueError("Cannot publish an empty forecast roster")
    rates = partial[0].loc[lambda rows: rows.rate_pct.gt(0), ACTION[1:]].drop_duplicates()
    monthly, quarter, support = finish_aggregation(
        partial, support_metadata(model, segments, rates)
    )
    if support_path is not None:
        support.to_parquet(support_path, index=False)
    return monthly, quarter


def _json_safe(data):
    if isinstance(data, dict):
        return {key: _json_safe(value) for key, value in data.items()}
    if isinstance(data, list):
        return [_json_safe(value) for value in data]
    return None if pd.isna(data) else data


def _fit_baseline_only():
    """Use a predeclared configuration for the initial integration handoff."""
    return (
        "statistical_uplift",
        {
            "baseline_method": "control_trend",
            "pooling_method": "count",
            "alpha": 50,
            "adjustment": "cuped",
        },
        {
            "selection_reason": "Predeclared statistical settings for the initial pipeline smoke run.",
        },
        None,
    )


def run_training(config, *, batch_size=512, bootstrap_draws=300, baseline_only=False):
    paths = {name: ROOT / path for name, path in config["paths"].items()}
    artifacts, processed, raw = (
        paths[name] for name in ("artifacts", "processed_data", "raw_data")
    )
    periods = config["periods"]
    panel_path = processed / "panel.parquet"
    features_path = processed / "user_features.parquet"
    ledger_path = processed / "organic_spend.parquet"
    segment_path = artifacts / "segments.parquet"
    sources = [
        panel_path,
        features_path,
        ledger_path,
        segment_path,
        raw / "categories.csv",
        raw / "offer_rules.json",
    ]
    source_entries = {path.name: file_entry(path) for path in sources}
    panel = pd.read_parquet(panel_path, columns=[*PANEL_COLUMNS, "m_c", "cashback_rub"])
    feature_ids = pd.read_parquet(features_path, columns=["user_id"])
    segments = pd.read_parquet(segment_path)
    ledger = pd.read_parquet(ledger_path)
    rules = load_offer_rules(config)
    _, categories = read_dimensions(raw)
    excluded = panel.month.ge(periods["history_end_exclusive"][:7])
    if excluded.any():
        raise ValueError("The supplied historical panel includes forecast-period outcomes")
    if panel.month.max() != periods["test_end"]:
        raise ValueError("The historical panel does not cover the final training month")
    if baseline_only:
        selected, options, report, backtest = _fit_baseline_only()
    else:
        selected, options, report, backtest = compare_models(
            panel, segments, categories, ledger, config, rules
        )
    final = with_options(config, end=periods["test_end"], selected_model=selected, **options)
    model, fit = train_uplift_model(panel, segments, final)
    report.update(
        selected_model=selected,
        final_fit=fit,
        final_fit_end=periods["test_end"],
        **{
            key: periods[key]
            for key in (
                "train_start",
                "train_end",
                "validation_start",
                "validation_end",
                "test_start",
                "test_end",
            )
        },
        random_state=config["project"]["random_state"],
        input_files=source_entries,
        support_definition=(
            "30 unique clients per arm and 3 matched months with >=3 observations per arm "
            "in a category, segment, month and 2024 activity layer; |SMD| <= 0.25 on 2024 spend. "
            "A positive response cannot reverse sign under the unit-slope adjustment."
        ),
        fallback_policy=(
            "Pool only matched comparisons for the same category, rate and activity, "
            "with local evidence and acceptable local balance. Cold Start cannot borrow "
            "active segments' response. A segment needs a supported active layer and at most "
            f"{MAX_INACTIVE_SHARE:.0%} inactive clients. An inactive client without layer support "
            "uses the baseline_only "
            "fallback with zero uplift and full cashback cost in qualifying segments."
        ),
        limitations=[
            "Policy evaluation is conditional on historical overlap and measured covariates.",
            "August–September was used in prior segmentation evaluation; Q4 outcomes are hidden.",
            "The same estimated monthly effect is applied across the fixed quarter.",
            "Intervals condition on the trained baseline, CUPED slope, pooling weights and screens.",
        ],
        is_mock=False,
        models=[
            {
                "model_name": name,
                **{
                    key: metrics[key]
                    for key in ("mae_rub", "rmse_rub", "wape_pct", "uplift_calibration_error_rub")
                },
                "policy_value_estimate_rub": (
                    report["holdout"]["policies"][name]["profit_rub"]
                    if report["holdout"]["policies"][name]["coverage"] == 1.0
                    else None
                ),
                "policy_evaluation_method": POLICY_METHOD,
            }
            for name, metrics in report.get("holdout", {}).get("models", {}).items()
        ],
    )
    with TemporaryDirectory(dir=artifacts) as staging:
        stage = Path(staging)
        user_path = stage / "user_predictions.parquet"
        start = perf_counter()
        batches = iter_user_predictions(
            model, feature_ids, segments, categories, config, rules=rules, batch_size=batch_size
        )
        support_path = stage / "segment_support.parquet"
        monthly, quarter = write_forecasts(
            user_path, batches, segments, model, support_path=support_path
        )
        diagnostics = pd.read_parquet(support_path)
        report["segment_support"] = {
            "max_inactive_share": MAX_INACTIVE_SHARE,
            "positive_scenarios": len(diagnostics),
            "supported_scenarios": int(diagnostics.is_supported.sum()),
            "meets_activity_rule": int(diagnostics.meets_activity_rule.sum()),
            "screened_scenarios": int(diagnostics.exclusion_reason.eq(HEAVY_TAIL_REASON).sum()),
        }
        report["inference_seconds"] = perf_counter() - start
        quarter = bootstrap_quarter(
            panel, model, segments, categories, final, rules, quarter, bootstrap_draws
        )
        report["bootstrap"] = {
            "requested_draws": bootstrap_draws,
            "positive_scenarios_with_intervals": int(
                (quarter.rate_pct.gt(0) & quarter.uplift_std_error_rub.notna()).sum()
            ),
        }
        users = pd.read_parquet(user_path)
        validate_predictions(
            users,
            monthly,
            quarter,
            segments,
            categories,
            rules,
            periods["history_end_exclusive"],
            selected,
        )
        del users
        monthly.to_parquet(stage / "monthly_predictions.parquet", index=False)
        quarter.to_parquet(stage / "predictions.parquet", index=False)
        model.diagnostics.to_parquet(stage / "treatment_support.parquet", index=False)
        if backtest is not None:
            backtest.to_parquet(stage / "backtest_results.parquet", index=False, compression="zstd")
        with (stage / "model.pkl").open("wb") as stream:
            pickle.dump(model, stream, protocol=5)
        write_json(stage / "model_metrics.json", _json_safe(report))
        model_id = f"{selected}-{digest(stage / 'model.pkl')[:16]}"
        config_hash = hashlib.sha256(json.dumps(final, sort_keys=True).encode()).hexdigest()
        entries = {
            path.name: file_entry(path) for path in stage.iterdir() if path.name != "model.pkl"
        }
        entries.update((p.name, source_entries[p.name]) for p in (segment_path, ledger_path))
        model_path = paths["models"] / f"{model_id}.pkl"
        model_key = os.path.relpath(model_path, artifacts).replace(os.sep, "/")
        entries[model_key] = file_entry(stage / "model.pkl")
        identity = config_hash + json.dumps(
            {
                name: entries[name]["sha256"]
                for name in (
                    "user_predictions.parquet",
                    "monthly_predictions.parquet",
                    "predictions.parquet",
                    "segments.parquet",
                    "organic_spend.parquet",
                    model_key,
                )
            },
            sort_keys=True,
        )
        cutoff = date.fromisoformat(periods["history_end_exclusive"])
        manifest = {
            "contract_version": config["project"]["contract_version"],
            "is_mock": False,
            "run_id": "ml2-" + hashlib.sha256(identity.encode()).hexdigest()[:16],
            "model_id": model_id,
            "segmentation_id": "segments-" + source_entries[segment_path.name]["sha256"][:16],
            "selected_model": selected,
            "decision_screens": {str(HEAVY_TAIL_CATEGORY_ID): HEAVY_TAIL_REASON},
            "history_end": (cutoff - timedelta(days=1)).isoformat(),
            "forecast_start": periods["forecast_start"],
            "forecast_end": periods["forecast_end"],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "git_commit": os.environ.get("TBANK_REVISION")
            or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "raw_data_hash": hashlib.sha256(
                "".join(
                    digest(raw / name)
                    for name in (
                        "transactions.csv",
                        "users.csv",
                        "offers_log.csv",
                        "categories.csv",
                        "offer_rules.json",
                    )
                ).encode()
            ).hexdigest(),
            "config_hash": config_hash,
            "random_state": config["project"]["random_state"],
            "files": entries,
        }
        write_json(stage / "ml_handoff.json", manifest)
        lock = sqlite3.connect(artifacts / ".publish.lock", timeout=30)
        try:
            lock.execute("BEGIN EXCLUSIVE")
            if any(file_entry(path) != source_entries[path.name] for path in sources):
                raise ValueError("An ML2 input changed during training")
            model_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(stage / "model.pkl", model_path)
            for path in stage.iterdir():
                if path.name != "ml_handoff.json":
                    os.replace(path, artifacts / path.name)
            os.replace(stage / "ml_handoff.json", artifacts / "ml_handoff.json")
        finally:
            lock.close()
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/config.yaml")
    parser.add_argument("--batch-size", type=int, default=512)
    parser.add_argument("--bootstrap-draws", type=int, default=300)
    parser.add_argument("--baseline-only", action="store_true")
    args = parser.parse_args()
    if args.batch_size < 1 or args.bootstrap_draws < 0:
        parser.error("Invalid batch size or number of bootstrap draws")
    result = run_training(
        load_config(args.config),
        batch_size=args.batch_size,
        bootstrap_draws=args.bootstrap_draws,
        baseline_only=args.baseline_only,
    )
    print(result["run_id"], result["selected_model"])


if __name__ == "__main__":
    main()
