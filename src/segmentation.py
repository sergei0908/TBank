"""Fit and describe behavioral segments from historical transactions."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import (
    adjusted_rand_score,
    calinski_harabasz_score,
    davies_bouldin_score,
    silhouette_score,
)
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from .features import build_features
from .preprocessing import read_dimensions

RANDOM_STATE = 42
FEATURE_CUTOFF = "2025-01"
NUMERIC_FEATURES = [
    "avg_monthly_spend_rub", "avg_transaction_rub", "n_transactions",
    "recency_days", "spend_std_rub",
]
BEHAVIOR_FEATURES = ["online_share", "category_entropy"]


def _matrix(features: pd.DataFrame) -> np.ndarray:
    category_shares = sorted(col for col in features if col.startswith("category_")
                             and col.endswith("_share"))
    numeric = np.log1p(features[NUMERIC_FEATURES].to_numpy(dtype=float))
    behavior = features[BEHAVIOR_FEATURES].to_numpy(dtype=float)
    scale = StandardScaler()
    scaled = scale.fit_transform(np.column_stack([numeric, behavior]))
    # Bound the influence of atypical values, and give the category mix block
    # comparable influence to a behavioral feature instead of one per column.
    mix = np.sqrt(features[category_shares].to_numpy(dtype=float))
    return np.column_stack([np.clip(scaled, -4, 4), 2 * mix])


def _rule_labels(features: pd.DataFrame) -> np.ndarray:
    labels = np.full(len(features), "regular", dtype=object)
    labels[features["online_share"].ge(0.5)] = "online"
    labels[features["avg_monthly_spend_rub"].ge(40_000)] = "high_spend"
    labels[features["avg_monthly_spend_rub"].lt(5_000)] = "low_spend"
    return labels


def clustering_quality(
    x: np.ndarray, labels: np.ndarray, method: str, **extra: object,
) -> dict:
    counts = pd.Series(labels).value_counts()
    result = {
        "method": method, "n_segments_with_history": len(counts),
        "group_sizes": sorted(counts.tolist()), "min_group_size": int(counts.min()),
        "silhouette_score": None, "davies_bouldin_score": None,
        "calinski_harabasz_score": None, **extra,
    }
    if 1 < len(counts) < len(labels):
        result.update(
            silhouette_score=float(silhouette_score(x, labels)),
            davies_bouldin_score=float(davies_bouldin_score(x, labels)),
            calinski_harabasz_score=float(calinski_harabasz_score(x, labels)),
        )
    return result


def _model(x: np.ndarray, k: int, seed: int) -> np.ndarray:
    return KMeans(n_clusters=k, random_state=seed, n_init=10).fit_predict(x)


def _period_ari(
    period_features: tuple[pd.DataFrame, pd.DataFrame] | None,
    method: str,
    seed: int,
    k: int | None = None,
) -> tuple[float | None, int]:
    if period_features is None:
        return None, 0
    mappings = []
    for period in period_features:
        active = period.loc[period["has_transaction_history"]]
        if method == "kmeans":
            if len(active) <= k:
                return None, 0
            labels = _model(_matrix(active), k, seed)
        elif method == "rule_based":
            labels = _rule_labels(active)
        else:
            labels = active["bank_segment"].fillna("unknown").to_numpy(dtype=str)
        mappings.append(pd.Series(labels, index=active["user_id"]))
    common = mappings[0].index.intersection(mappings[1].index)
    if len(common) < 2:
        return None, len(common)
    return float(adjusted_rand_score(mappings[0].loc[common], mappings[1].loc[common])), len(common)


def fit_segments(
    user_features: pd.DataFrame,
    config: dict,
    *,
    period_features: tuple[pd.DataFrame, pd.DataFrame] | None = None,
) -> tuple[pd.DataFrame, dict]:
    """Compare banking, rule-based and KMeans segments, then assign every client."""
    seed = int(config.get("project", {}).get("random_state", RANDOM_STATE))
    options = config.get("segmentation", {})
    candidates = options.get("candidate_clusters", range(3, 11))
    minimum = options.get("min_group_size", 50)
    active = user_features.loc[user_features["has_transaction_history"]].sort_values("user_id")
    comparison = []
    chosen = None
    segment_labels = pd.Series(dtype=object)
    if len(active):
        x = _matrix(active)
        baselines = {
            "bank_segment": active["bank_segment"].fillna("unknown").to_numpy(dtype=str),
            "rule_based": _rule_labels(active),
        }
        with threadpool_limits(limits=1):
            for method, labels in baselines.items():
                temporal, common = _period_ari(period_features, method, seed)
                comparison.append(clustering_quality(x, labels, method, temporal_ari=temporal,
                                           temporal_n_common=common))
            kmeans_fits = []
            for k in sorted(set(candidates)):
                if not 1 < k < len(active):
                    continue
                labels = _model(x, k, seed)
                seed_scores = [adjusted_rand_score(labels, _model(x, k, s)) for s in (seed + 1, seed + 2)]
                temporal, common = _period_ari(period_features, "kmeans", seed, k)
                report = clustering_quality(x, labels, "kmeans", k=k, seed_ari=float(min(seed_scores)),
                                  temporal_ari=temporal, temporal_n_common=common)
                comparison.append(report)
                if (report["min_group_size"] >= minimum and report["seed_ari"] >= 0.75
                        and report["silhouette_score"] is not None):
                    kmeans_fits.append((report, labels))
        if kmeans_fits:
            best_silhouette = max(report["silhouette_score"] for report, _ in kmeans_fits)
            competitive = [(report, labels) for report, labels in kmeans_fits
                           if report["silhouette_score"] >= best_silhouette - 0.02]
            chosen, labels = max(competitive, key=lambda fit: (
                fit[0]["temporal_ari"] if fit[0]["temporal_ari"] is not None else -1,
                fit[0]["silhouette_score"], -fit[0]["k"],
            ))
        else:
            chosen, labels = comparison[1], baselines["rule_based"]
        segment_labels = pd.Series(labels, index=active["user_id"])
    result = user_features[["user_id", "bank_segment", "has_transaction_history"]].copy()
    result = result.rename(columns={"has_transaction_history": "is_cold_start"})
    result["is_cold_start"] = ~result["is_cold_start"]
    groups = active.assign(group=active["user_id"].map(segment_labels)).groupby("group", sort=True)
    ordered = groups["avg_monthly_spend_rub"].mean().sort_values(kind="stable").index
    ids = {group: number for number, group in enumerate(ordered, start=1)}
    result["segment_id"] = result["user_id"].map(segment_labels.map(ids)).fillna(0).astype("int32")
    result["segment_name"] = pd.Series("Без истории покупок", index=result.index, dtype="string")
    for group, segment_id in ids.items():
        members = groups.get_group(group)
        spend = members["avg_monthly_spend_rub"].mean()
        check = members["avg_transaction_rub"].mean()
        result.loc[result["segment_id"].eq(segment_id), "segment_name"] = (
            f"Группа {segment_id} · {spend / 1_000:.1f} тыс. ₽/мес, чек {check:.0f} ₽"
        )

    metrics = {
        "selected_method": chosen["method"] if chosen is not None else "cold_start_only",
        "n_segments": int(result["segment_id"].nunique()), "random_state": seed,
        "feature_period_start": "2024-01", "feature_period_end": "2024-12",
        **{metric: chosen.get(metric) if chosen is not None else None for metric in (
            "silhouette_score", "davies_bouldin_score", "calinski_harabasz_score",
            "k", "seed_ari", "temporal_ari", "temporal_n_common",
        )},
        "n_cold_start": int(result["is_cold_start"].sum()), "alternatives": comparison,
        "selection_rule": (
            f"KMeans requires at least {minimum} active clients per group and seed ARI >= 0.75. "
            "Among runs within 0.02 of the best eligible silhouette, prioritize half-year ARI. "
            "Fall back to behavioral rules if no KMeans run qualifies."
        ),
        "limitations": [
            "Clustering and stability scores exclude cold-start clients.",
            "The banking segment has an unknown snapshot date and is a diagnostic comparison only.",
            "Clustering scores and half-year stability do not estimate cashback policy value.",
        ],
    }
    return result[["user_id", "segment_id", "segment_name", "bank_segment", "is_cold_start"]], metrics


def build_profiles(
    panel: pd.DataFrame, features: pd.DataFrame, segments: pd.DataFrame, categories: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Summarize 2024 behavior for each segment and every real category."""
    joined = features.merge(segments[["user_id", "segment_id", "segment_name", "is_cold_start"]],
                            on="user_id", validate="one_to_one")
    joined["online_share"] = joined["online_share"].fillna(0)
    joined["monthly_transactions"] = joined["n_transactions"] / 12
    profiles = joined.groupby(["segment_id", "segment_name"], sort=True, dropna=False).agg(
        n_clients=("user_id", "size"),
        avg_monthly_spend_rub=("avg_monthly_spend_rub", "mean"),
        avg_transaction_rub=("avg_transaction_rub", "mean"),
        avg_monthly_transactions=("monthly_transactions", "mean"),
        avg_active_categories=("n_active_categories", "mean"),
        avg_online_share=("online_share", "mean"),
        n_cold_start_clients=("is_cold_start", "sum"),
    ).reset_index().astype({
        "n_clients": "int32", "n_cold_start_clients": "int32", "avg_active_categories": "float64",
    })
    base = panel.loc[panel["month"].lt(FEATURE_CUTOFF)]
    per_client = base.groupby(["user_id", "category_id"], sort=False).agg(
        total_spend_2024_rub=("spend_rub", "sum"), n_transactions=("n_transactions", "sum"),
    ).reset_index().merge(segments[["user_id", "segment_id"]], on="user_id", validate="many_to_one")
    per_client["active"] = per_client["n_transactions"].gt(0)
    category_profiles = per_client.groupby(["segment_id", "category_id"], sort=True).agg(
        n_clients=("user_id", "size"), n_active_clients=("active", "sum"),
        total_spend_2024_rub=("total_spend_2024_rub", "sum"),
        n_transactions=("n_transactions", "sum"),
    ).reset_index().merge(categories[["category_id", "name"]], on="category_id", validate="many_to_one")
    category_profiles = category_profiles.rename(columns={"name": "category_name"}).astype({
        "n_clients": "int32", "n_active_clients": "int32", "n_transactions": "int64",
    })
    category_profiles["avg_monthly_spend_per_client_rub"] = (
        category_profiles["total_spend_2024_rub"] / category_profiles["n_clients"] / 12
    )
    total = category_profiles.groupby("segment_id")["total_spend_2024_rub"].transform("sum")
    category_profiles["category_share"] = category_profiles["total_spend_2024_rub"].div(
        total.replace(0, np.nan)).fillna(0)
    descriptions = {}
    for segment_id, group in category_profiles.groupby("segment_id"):
        top = group.loc[group["total_spend_2024_rub"].gt(0)].nlargest(3, "category_share")
        descriptions[segment_id] = (
            "Наибольшие доли расходов: " + ", ".join(
                f"{row.category_name} ({row.category_share:.1%})" for row in top.itertuples()
            ) if len(top) else "У клиентов группы нет успешных покупок за 2024 год."
        )
    profiles["segment_description"] = profiles["segment_id"].map(descriptions).astype("string")
    return profiles, category_profiles


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("hackathon_cashback"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = parser.parse_args()
    users, categories = read_dimensions(args.data)
    panel = pd.read_parquet(args.processed / "panel.parquet")
    features = build_features(panel, users, FEATURE_CUTOFF)
    halves = (
        build_features(panel, users, "2024-07"),
        build_features(panel, users, FEATURE_CUTOFF, start_month="2024-07"),
    )
    segments, metrics = fit_segments(features, {}, period_features=halves)
    profiles, category_profiles = build_profiles(panel, features, segments, categories)
    args.artifacts.mkdir(parents=True, exist_ok=True)
    features.to_parquet(args.processed / "user_features.parquet", index=False)
    for name, frame in (("segments", segments), ("segment_profiles", profiles),
                        ("segment_category_profiles", category_profiles)):
        frame.to_parquet(args.artifacts / f"{name}.parquet", index=False)
    (args.artifacts / "segmentation_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8",
    )
    print(f"Segments: {metrics['n_segments']}; method: {metrics['selected_method']}; clients: {len(segments):,}")


if __name__ == "__main__":
    main()
