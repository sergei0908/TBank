"""Run the backend decision pipeline on a verified ML handoff or demo fixture."""

import argparse
import hashlib
import io
import json
import logging
import math
import os
import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from .config import ROOT, load_config
from .economics import build_candidates, eligible_budget_base
from .optimizer import optimize_cashback
from .schemas import validate_predictions
from .storage import publish, write_json
from .validation import (
    CSV_COLUMNS,
    build_selected_offers,
    build_submission,
    export_submission,
    validate_dashboard_totals,
    validate_submission,
)

LOG = logging.getLogger(__name__)
PREDICTIONS = ("user_predictions", "monthly_predictions", "predictions")


def _summary(recs, selected, segments, budget, info, options, service_weight):
    count = len(selected)
    used = float(recs.nominal_cost_rub.sum())
    covered = int(selected.user_id.nunique())
    spend = float(recs.expected_cashback_cost_rub.sum())
    revenue = float(recs.incremental_revenue_rub.sum())
    profit = float(recs.incremental_profit_rub.sum())
    status = info["solver_status"]
    if info["mip_gap"] is not None:
        status = f"{status} (mip_gap={info['mip_gap']})"
    return dict(
        total_budget_rub=budget,
        nominal_cost_rub=used,
        remaining_budget_rub=budget - used,
        budget_utilization_pct=100 * used / budget if budget else None,
        expected_cashback_cost_rub=spend,
        baseline_spend_rub=float(recs.baseline_spend_rub.sum()),
        predicted_spend_rub=float(recs.predicted_spend_rub.sum()),
        incremental_spend_rub=float(recs.uplift_rub.sum()),
        incremental_revenue_rub=revenue,
        service_score_rub=revenue - (1 - service_weight) * spend,
        incremental_profit_rub=profit,
        roi_pct=100 * profit / spend if spend else None,
        total_score_rub=float(recs.score_rub.sum()),
        n_clients_total=len(segments),
        n_clients_covered=covered,
        coverage_pct=100 * covered / len(segments) if len(segments) else None,
        n_segments_total=int(segments.segment_id.nunique()),
        n_segments_covered=int(recs.segment_id.nunique()),
        n_selected_offers=len(recs),
        n_submission_rows=count,
        optimizer=info["optimizer"],
        solver_status=status,
        is_optimal=info["is_optimal"],
        objective_mode=options["objective_mode"],
        lambda_client_value=options["lambda_client_value"],
        risk_beta=options["risk_beta"],
    )


def _reconcile_budget(summary: dict, report: dict) -> None:
    """Compare two representations in rubles after strict validator arithmetic."""
    if report["budget_valid"] is not True:
        raise ValueError("Official budget exceeded or unverified")
    for field in ("total_budget_rub", "nominal_cost_rub"):
        if not math.isclose(summary[field], report[field], rel_tol=0, abs_tol=1e-6):
            raise ValueError(f"Budget mismatch for {field}: {summary[field]} vs {report[field]}")
    summary["is_budget_valid"] = True


def run_pipeline(
    config: dict,
    *,
    mock: bool = False,
    handoff: Path | None = None,
    exclude_categories: tuple[int, ...] = (),
    legacy_inclusive_as_of: bool = False,
) -> Path:
    """Validate ML inputs, optimize one quarterly policy and publish a checked result manifest."""
    paths = config["paths"]
    artifacts = ROOT / paths["artifacts"]
    inputs = handoff.parent if handoff else artifacts / "mock" if mock else artifacts
    manifest_path = handoff or inputs / ("manifest.json" if mock else "ml_handoff.json")
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"Missing ML handoff {manifest_path}; required: {', '.join(PREDICTIONS)}"
        )
    meta = json.loads(manifest_path.read_text())
    if (
        meta.get("is_mock") is not mock
        or meta.get("contract_version") != config["project"]["contract_version"]
    ):
        raise ValueError("Wrong input mode or contract version")
    for field in ("run_id", "model_id", "segmentation_id", "selected_model"):
        if not meta.get(field):
            raise ValueError(f"Missing handoff metadata: {field}")
    raw = inputs if mock else ROOT / paths["raw_data"]
    processed = inputs if mock else ROOT / paths["processed_data"]
    periods = config["periods"]
    cutoff = (date.fromisoformat(periods["history_end_exclusive"]) - timedelta(days=1)).isoformat()
    if [meta.get(k) for k in ("history_end", "forecast_start", "forecast_end")] != [
        cutoff,
        periods["forecast_start"],
        periods["forecast_end"],
    ]:
        raise ValueError("Wrong handoff cutoff or forecast horizon")
    paths_by_name = {name: inputs / f"{name}.parquet" for name in PREDICTIONS}
    paths_by_name["segments"] = (
        inputs / "segments.parquet"
        if (inputs / "segments.parquet").exists()
        else artifacts / "segments.parquet"
    )
    paths_by_name["organic_spend"] = processed / "organic_spend.parquet"
    tables = {}
    hashes = {}
    for name, path in paths_by_name.items():
        with path.open("rb") as stream:
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
            entry = meta["files"].get(path.name)
            if (name != "organic_spend" or entry is not None) and (
                not entry or entry.get("sha256") != sha
            ):
                raise ValueError(f"Missing or mismatched handoff checksum: {path.name}")
            stream.seek(0)
            tables[name] = pd.read_parquet(stream)
            if entry and entry["rows"] != len(tables[name]):
                raise ValueError(f"Wrong handoff row count: {path.name}")
        hashes[path.name] = sha
    rules_bytes = (raw / "offer_rules.json").read_bytes()
    catalog_bytes = (raw / "categories.csv").read_bytes()
    rules = json.loads(rules_bytes)
    categories = pd.read_csv(io.BytesIO(catalog_bytes), sep=";")
    if mock:
        for filename, content in (
            ("categories.csv", catalog_bytes),
            ("offer_rules.json", rules_bytes),
        ):
            if meta["files"][filename]["sha256"] != hashlib.sha256(content).hexdigest():
                raise ValueError(f"Wrong mock rule/catalog checksum: {filename}")
    if [periods["forecast_start"], periods["forecast_end"]] != rules["months"]["evaluation"]:
        raise ValueError("Rule horizon differs from forecast period")
    users, monthly, quarter = (tables[name] for name in PREDICTIONS)
    segments, ledger = tables["segments"], tables["organic_spend"]
    validate_predictions(
        users,
        monthly,
        quarter,
        segments,
        categories,
        rules,
        cutoff if legacy_inclusive_as_of else periods["history_end_exclusive"],
        meta["selected_model"],
    )
    cfg = dict(config, paths=dict(paths, raw_data=str(raw)))
    bases = eligible_budget_base(ledger, segments, categories)
    candidates = build_candidates(quarter, ledger, segments, categories, cfg)
    excluded = sorted(set(exclude_categories))
    if excluded:
        if not set(excluded).issubset(categories.category_id):
            raise ValueError(f"Unknown scenario categories: {excluded}")
        mask = candidates.category_id.isin(excluded)
        candidates.loc[mask, "is_candidate"] = False
        candidates.loc[mask, "exclusion_reason"] = "excluded_by_scenario"
    budget = float(
        bases.sum() * rules["evaluation_horizon_months"] * rules["budget_share_of_organic_spend"]
    )
    recs, info = optimize_cashback(
        candidates, budget, rules["max_categories_per_client_month"], config=cfg
    )
    selected = build_selected_offers(recs, segments, users, ledger, categories)
    destination = artifacts / "mock" / "decision" if mock else artifacts
    if excluded:
        destination = destination / "scenarios" / ("exclude-" + "-".join(map(str, excluded)))
    if (
        destination.resolve() == manifest_path.parent.resolve()
        and manifest_path.name == "manifest.json"
    ):
        raise ValueError(
            "Keep the input handoff manifest separate from the result manifest (use --handoff)"
        )
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination) as temporary:
        stage = Path(temporary) / "bundle"
        stage.mkdir()
        csv_name = "preview.csv" if mock else "submission.csv"
        if mock:
            csv = build_submission(recs, segments)
            if not selected[CSV_COLUMNS].equals(csv):
                raise ValueError("Demo assignments do not match segment policy")
            csv.to_csv(stage / csv_name, sep=";", index=False)
            report = validate_submission(stage / csv_name, segments, categories, ledger, rules)
            report.update(prediction_aggregation_consistency=True, selected_offers_consistency=True)
        else:
            report = export_submission(
                stage / csv_name,
                recs,
                segments,
                users,
                ledger,
                categories,
                rules,
                raw,
                manifest=meta,
            )
        if not report["is_valid"]:
            raise ValueError(f"Validation failed: {report['errors']}")
        summary = _summary(
            recs,
            selected,
            segments,
            budget,
            info,
            config["optimization"],
            rules["lambda_client_value_weight"],
        )
        _reconcile_budget(summary, report)
        counts = {csv_name: len(selected)}
        for name, frame in (
            ("segments", segments),
            ("monthly_predictions", monthly),
            ("predictions", quarter),
            ("candidates", candidates),
            ("recommendations", recs),
            ("selected_offers", selected),
        ):
            filename = name + ".parquet"
            frame.to_parquet(stage / filename, index=False)
            counts[filename] = len(frame)
        validate_dashboard_totals(stage, csv_name, summary)
        report["dashboard_consistency"] = True
        for name, data in (("budget_summary.json", summary), ("validation_report.json", report)):
            write_json(stage / name, data)
            counts[name] = 1
        revision = (
            os.environ.get("TBANK_REVISION")
            or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        )
        inputs_hash = {
            **hashes,
            "categories.csv": hashlib.sha256(catalog_bytes).hexdigest(),
            "offer_rules.json": hashlib.sha256(rules_bytes).hexdigest(),
        }
        cfg_hash = hashlib.sha256(
            json.dumps(config, sort_keys=True, default=str).encode()
        ).hexdigest()
        identity = json.dumps(
            [revision, meta["run_id"], inputs_hash, cfg_hash, excluded, legacy_inclusive_as_of],
            sort_keys=True,
        )
        manifest = dict(
            meta,
            run_id=("demo-" if mock else "decision-")
            + hashlib.sha256(identity.encode()).hexdigest()[:16],
            input_run_id=meta["run_id"],
            excluded_category_ids=excluded,
            legacy_inclusive_as_of=legacy_inclusive_as_of,
            git_commit=revision,
            raw_data_hash=meta.get("raw_data_hash"),
            random_state=config["project"]["random_state"],
            input_hashes=inputs_hash,
            config_hash=cfg_hash,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        output = publish(
            stage,
            destination,
            manifest,
            counts,
            None if mock or excluded else ROOT / paths["submission"],
        )
        LOG.info(
            "%s: %d recommendations, %d client offers; %s",
            manifest["run_id"],
            len(recs),
            len(selected),
            output,
        )
        return output


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mock", action="store_true", help="Generate and run the synthetic fixture"
    )
    parser.add_argument(
        "--handoff", type=Path, help="ML input manifest with checksums and run identity"
    )
    parser.add_argument("--submission", type=Path, help="Destination for the verified final CSV")
    parser.add_argument("--config", type=Path, default=ROOT / "configs/config.yaml")
    parser.add_argument(
        "--exclude-categories",
        nargs="+",
        type=int,
        default=(),
        help="Publish an isolated scenario excluding these category IDs",
    )
    parser.add_argument(
        "--legacy-inclusive-as-of",
        action="store_true",
        help="Replay a handoff produced with the old inclusive forecast date",
    )
    args = parser.parse_args()
    if args.exclude_categories and args.submission:
        parser.error("Scenario CSV is published inside its own snapshot")
    config = load_config(args.config)
    if args.submission:
        config["paths"]["submission"] = str(args.submission)
    if args.mock and not args.handoff:
        from scripts.generate_mock_data import generate

        generate(ROOT / config["paths"]["artifacts"] / "mock")
    run_pipeline(
        config,
        mock=args.mock,
        handoff=args.handoff,
        exclude_categories=args.exclude_categories,
        legacy_inclusive_as_of=args.legacy_inclusive_as_of,
    )
