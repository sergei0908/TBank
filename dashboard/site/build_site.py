"""Собирает статический сайт-дашборд Cashback Intelligence из снимка решения BE.

Данные снимка и проверок аналитика встраиваются в один файл index.html: он открывается
двойным щелчком, без сервера и интернета. Шаблон — dashboard/site/template.html.

Запуск из корня репозитория:
    python dashboard/site/build_site.py --snapshot <каталог снимка decision-...>
Без --snapshot берётся artifacts/manifest.json → snapshot_path.
Выход: dashboard/site/index.html
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "artifacts"
AN = ART / "analytics"
HERE = Path(__file__).resolve().parent


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _clean(value):
    """NaN/inf → None, numpy → python, рекурсивно."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value


def _records(frame: pd.DataFrame) -> list[dict]:
    return _clean(frame.to_dict(orient="records"))


def resolve_snapshot(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    manifest = _json(ART / "manifest.json")
    return (ART / manifest["snapshot_path"]).resolve()


def short_name(segment_id: int, name: str) -> str:
    return "Без истории" if segment_id == 0 else name.split(" · ")[0]


def build(snapshot: Path) -> dict:
    manifest = _json(snapshot / "manifest.json")
    budget = _json(snapshot / "budget_summary.json")
    validation = _json(snapshot / "validation_report.json")
    run_id = manifest["run_id"]

    seg = pd.read_parquet(snapshot / "segments.parquet")
    names = seg.groupby("segment_id")["segment_name"].first()
    profiles = pd.read_parquet(ART / "segment_profiles.parquet").set_index("segment_id")
    cat_prof = pd.read_parquet(ART / "segment_category_profiles.parquet")

    recs = pd.read_parquet(snapshot / "recommendations.parquet")
    recs = recs[recs["is_selected"].astype(bool)]
    cand = pd.read_parquet(snapshot / "candidates.parquet")
    cand = cand[cand["eligible"].astype(bool)]
    pred = pd.read_parquet(snapshot / "predictions.parquet")
    monthly = pd.read_parquet(snapshot / "monthly_predictions.parquet")

    segments = []
    for sid, name in names.items():
        sid = int(sid)
        p = profiles.loc[sid] if sid in profiles.index else None
        top = (
            cat_prof[cat_prof["segment_id"] == sid]
            .sort_values("category_share", ascending=False)
            .head(3)
        )
        segments.append(
            {
                "id": sid,
                "name": short_name(sid, name),
                "full_name": name,
                "n_clients": int((seg["segment_id"] == sid).sum()),
                "cold": bool(seg.loc[seg["segment_id"] == sid, "is_cold_start"].all()),
                "monthly_spend": float(p["avg_monthly_spend_rub"]) if p is not None else 0.0,
                "avg_check": float(p["avg_transaction_rub"]) if p is not None else 0.0,
                "tx_month": float(p["avg_monthly_transactions"]) if p is not None else 0.0,
                "online_share": float(p["avg_online_share"]) if p is not None else 0.0,
                "active_categories": float(p["avg_active_categories"]) if p is not None else 0.0,
                "top_categories": [
                    {"name": r.category_name, "share": float(r.category_share)}
                    for r in top.itertuples()
                    if r.category_share > 0
                ],
                "bank_segments": seg.loc[seg["segment_id"] == sid, "bank_segment"]
                .value_counts()
                .to_dict(),
            }
        )

    offer_cols = [
        "segment_id",
        "category_id",
        "category_name",
        "rate_pct",
        "n_clients",
        "baseline_spend_rub",
        "predicted_spend_rub",
        "uplift_rub",
        "uplift_ci_lower_rub",
        "uplift_ci_upper_rub",
        "m_c",
        "r_max_pct",
        "nominal_cost_rub",
        "expected_cashback_cost_rub",
        "incremental_revenue_rub",
        "incremental_profit_rub",
        "n_treated_observations",
        "n_control_observations",
        "is_supported",
    ]
    offers = recs[offer_cols].copy()
    gate_path = AN / "strategy_gate.parquet"
    if gate_path.exists():
        gate = pd.read_parquet(gate_path)
        gate = gate[gate["run_id"] == run_id][
            [
                "segment_id",
                "category_id",
                "rate_pct",
                "active_share",
                "hist_profit_rub",
                "hist_profit_low_rub",
                "hist_profit_high_rub",
                "verdict",
            ]
        ]
        offers = offers.merge(gate, on=["segment_id", "category_id", "rate_pct"], how="left")

    cand_cols = [
        "segment_id",
        "category_id",
        "category_name",
        "rate_pct",
        "n_clients",
        "baseline_spend_rub",
        "uplift_rub",
        "m_c",
        "nominal_cost_rub",
        "incremental_profit_rub",
        "is_supported",
        "is_candidate",
        "exclusion_reason",
    ]
    candidates = cand[cand_cols].copy()
    candidates["exclusion_reason"] = candidates["exclusion_reason"].astype("string").fillna("")

    keys = recs[["segment_id", "category_id", "rate_pct"]]
    sel_month = monthly.merge(keys, on=["segment_id", "category_id", "rate_pct"])
    sel_month = sel_month[
        ["segment_id", "category_id", "month", "baseline_spend_rub", "predicted_spend_rub"]
    ]

    positive = pred[pred["rate_pct"] > 0]
    support = positive.groupby("segment_id")["is_supported"].agg(["sum", "count"]).reset_index()
    support.columns = ["segment_id", "supported", "total"]
    counts = {
        "predictions": int(len(positive)),
        "predictions_supported": int(positive["is_supported"].sum()),
        "candidates": int(len(cand)),
        "candidates_positive": int(cand["is_candidate"].sum()),
        "recommendations": int(len(recs)),
        "recommendations_supported": int(recs["is_supported"].sum()),
    }

    metrics = _json(ART / "model_metrics.json")
    model = {}
    if metrics:
        holdout = metrics.get("holdout", {})
        model = {
            "selected": metrics.get("selected_model"),
            "selection_reason": metrics.get("selection_reason"),
            "train": [metrics.get("train_start"), metrics.get("train_end")],
            "validation": [metrics.get("validation_start"), metrics.get("validation_end")],
            "test": [metrics.get("test_start"), metrics.get("test_end")],
            "models": [
                {
                    "name": k,
                    "mae": v["mae_rub"],
                    "rmse": v["rmse_rub"],
                    "wape": v["wape_pct"],
                    "bias": v["bias_rub"],
                    "calibration": v["uplift_calibration_error_rub"],
                }
                for k, v in holdout.get("models", {}).items()
            ],
            "policies": {
                k: {
                    "offers": holdout["policies"][k]["offer_count"],
                    "nominal": holdout["policies"][k]["nominal_cost_rub"],
                    "profit": holdout["policies"][k]["profit_rub"],
                    "coverage": holdout["policies"][k]["coverage"],
                    "ci": holdout["policies"]["vs_no_cashback"].get(k, {}).get("paired_95_ci_rub"),
                }
                for k in ("statistical_uplift", "popularity_policy", "no_cashback")
                if k in holdout.get("policies", {})
            },
        }

    periods = pd.DataFrame()
    if (AN / "strategy_gate_periods.parquet").exists():
        periods = pd.read_parquet(AN / "strategy_gate_periods.parquet")
        periods = periods[periods["run_id"] == run_id]
    review = _json(AN / "model_review.json")
    econ = _json(AN / "economics_validation.json")
    walk = _json(AN / "walk_forward.json")
    effect = pd.DataFrame()
    if (AN / "campaign_effect_rate.parquet").exists():
        effect = pd.read_parquet(AN / "campaign_effect_rate.parquet")

    submission = next(
        (p for p in (snapshot / "submission.csv", snapshot / "preview.csv") if p.exists()), None
    )

    return _clean(
        {
            "meta": {
                "run_id": run_id,
                "ml2_run_id": manifest.get("input_run_id"),
                "model_id": manifest.get("model_id"),
                "selected_model": manifest.get("selected_model"),
                "history_end": manifest.get("history_end"),
                "forecast": [manifest.get("forecast_start"), manifest.get("forecast_end")],
                "created_at": manifest.get("created_at"),
                "is_mock": manifest.get("is_mock", False),
            },
            "budget": budget,
            "validation": validation,
            "segments": segments,
            "offers": _records(offers),
            "candidates": _records(candidates),
            "monthly": _records(sel_month),
            "support": _records(support),
            "counts": counts,
            "model": model,
            "periods": _records(periods) if len(periods) else [],
            "review": review,
            "econ": econ,
            "walk": walk.get("policies", []),
            "effect": _records(effect) if len(effect) else [],
            "submission_csv": submission.read_text(encoding="utf-8") if submission else "",
        }
    )


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--snapshot", help="каталог снимка decision-...")
    p.add_argument("--out", type=Path, default=HERE / "index.html")
    a = p.parse_args()
    snapshot = resolve_snapshot(a.snapshot)
    data = build(snapshot)
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = (HERE / "template.html").read_text(encoding="utf-8")
    a.out.write_text(html.replace("__DATA__", payload), encoding="utf-8")
    print(f"{a.out} · {data['meta']['run_id']} · {len(payload) / 1024:.0f} КБ данных")


if __name__ == "__main__":
    main()
