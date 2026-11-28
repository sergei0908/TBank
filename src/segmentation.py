"""Fit and describe behavioral segments from historical transactions."""
import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import (
    adjusted_rand_score,
    calinski_harabasz_score,
    davies_bouldin_score,
    pairwise_distances_argmin,
    silhouette_score,
)
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from .config import load_config
from .features import build_features
from .preprocessing import read_dimensions

RANDOM_STATE = 42
FEATURE_START = "2024-01"
FEATURE_CUTOFF = "2025-01"
SELECTED_K = 3
MODEL_FILE = "behavioral_segments.json"
MODEL_VERSION = 1
COLD_START_NAME = "Без истории покупок"
NUMERIC_FEATURES = [
    "avg_monthly_spend_rub", "avg_transaction_rub", "n_transactions",
    "recency_days", "spend_std_rub",
]
BEHAVIOR_FEATURES = ["online_share", "category_entropy"]


def _behavior_block(features: pd.DataFrame) -> np.ndarray:
    numeric = features[NUMERIC_FEATURES].to_numpy(dtype=float)
    behavior = features[BEHAVIOR_FEATURES].to_numpy(dtype=float)
    if (numeric < 0).any() or not np.isfinite(numeric).all() or not np.isfinite(behavior).all():
        raise ValueError("Active clients must have finite behavioral features and nonnegative amounts")
    return np.column_stack([np.log1p(numeric), behavior])


def _projection(
    features: pd.DataFrame, category_columns: list[str], mean: np.ndarray, scale: np.ndarray,
) -> np.ndarray:
    scaled = (_behavior_block(features) - mean) / scale
    shares = features[category_columns].to_numpy(dtype=float)
    if (shares < 0).any() or not np.isfinite(shares).all():
        raise ValueError("Category shares must be finite and nonnegative")
    # Limit atypical values and weight the complete category mix as one block.
    return np.column_stack([np.clip(scaled, -4, 4), 2 * np.sqrt(shares)])


def _fit_projection(features: pd.DataFrame) -> tuple[np.ndarray, list[str], StandardScaler]:
    columns = sorted(col for col in features if col.startswith("category_") and col.endswith("_share"))
    scaler = StandardScaler().fit(_behavior_block(features))
    return _projection(features, columns, scaler.mean_, scaler.scale_), columns, scaler


@dataclass(frozen=True)
class BehavioralSegmentModel:
    """Serializable scaler, centers and stable segment mapping from one fit."""

    version: int
    method: str
    random_state: int
    feature_period_start: str
    feature_cutoff: str
    category_columns: list[str]
    mean: list[float]
    scale: list[float]
    centers: list[list[float]]
    segment_ids: dict[str, int]
    segment_names: dict[str, str]

    def assign(self, features: pd.DataFrame) -> pd.DataFrame:
        if features["user_id"].isna().any() or not features["user_id"].is_unique:
            raise ValueError("Expected one non-null user_id per feature row")
        if features["has_transaction_history"].isna().any():
            raise ValueError("Missing transaction history flag")
        active = features["has_transaction_history"].astype(bool).to_numpy()
        result = features[["user_id", "bank_segment"]].copy()
        ids = np.zeros(len(features), dtype=np.int32)
        names = np.full(len(features), COLD_START_NAME, dtype=object)
        if active.any():
            observed = features.loc[active]
            if self.method == "kmeans":
                x = _projection(observed, self.category_columns, np.asarray(self.mean),
                                np.asarray(self.scale))
                with threadpool_limits(limits=1):
                    labels = pairwise_distances_argmin(x, np.asarray(self.centers))
            elif self.method == "rule_based":
                labels = _rule_labels(observed)
            else:
                raise ValueError("This snapshot was fitted without any active clients")
            keys = [str(label) for label in labels]
            if any(key not in self.segment_ids for key in keys):
                raise ValueError("The selected rule was not represented in the training snapshot")
            ids[active] = [self.segment_ids[key] for key in keys]
            names[active] = [self.segment_names[key] for key in keys]
        result["segment_id"] = ids
        result["segment_name"] = pd.array(names, dtype="string")
        result["is_cold_start"] = ~active
        return result[["user_id", "segment_id", "segment_name", "bank_segment", "is_cold_start"]]

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, allow_nan=False, indent=2)
                        + "\n", encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "BehavioralSegmentModel":
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        if snapshot.get("version") != MODEL_VERSION:
            raise ValueError("Unsupported behavioral segmentation model version")
        return cls(**snapshot)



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


def _fit_kmeans(x: np.ndarray, k: int, seed: int) -> KMeans:
    return KMeans(n_clusters=k, random_state=seed, n_init=10).fit(x)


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
            x, _, _ = _fit_projection(active)
            labels = _fit_kmeans(x, k, seed).labels_
        elif method == "rule_based":
            labels = _rule_labels(active)
        else:
            labels = active["bank_segment"].fillna("unknown").to_numpy(dtype=str)
        mappings.append(pd.Series(labels, index=active["user_id"]))
    common = mappings[0].index.intersection(mappings[1].index)
    if len(common) < 2:
        return None, len(common)
    return float(adjusted_rand_score(mappings[0].loc[common], mappings[1].loc[common])), len(common)


def fit_behavioral_model(
    user_features: pd.DataFrame,
    config: dict,
    *,
    period_features: tuple[pd.DataFrame, pd.DataFrame] | None = None,
) -> tuple[BehavioralSegmentModel, dict]:
    """Fit the behavioral policy model while recording diagnostic alternatives."""
    seed = int(config.get("project", {}).get("random_state", RANDOM_STATE))
    options = config.get("segmentation", {})
    candidates = set(options.get("candidate_clusters", range(3, 11)))
    fixed_k = options.get("n_clusters")
    if fixed_k is not None:
        candidates.add(fixed_k)
    minimum = options.get("min_group_size", 50)
    active = user_features.loc[user_features["has_transaction_history"]].sort_values("user_id")
    comparison = []
    chosen = None
    fitted = None
    scaler = None
    columns = []
    segment_labels = pd.Series(dtype=object)
    if len(active):
        x, columns, scaler = _fit_projection(active)
        baselines = {
            "bank_segment": active["bank_segment"].fillna("unknown").to_numpy(dtype=str),
            "rule_based": _rule_labels(active),
        }
        with threadpool_limits(limits=1):
            for method, labels in baselines.items():
                temporal, common = _period_ari(period_features, method, seed)
                comparison.append(clustering_quality(
                    x, labels, method, temporal_ari=temporal, temporal_n_common=common,
                ))
            kmeans_fits = []
            for k in sorted(candidates):
                if not 1 < k < len(active):
                    continue
                model = _fit_kmeans(x, k, seed)
                labels = model.labels_
                seed_scores = [
                    adjusted_rand_score(labels, _fit_kmeans(x, k, alt).labels_)
                    for alt in (seed + 1, seed + 2)
                ]
                temporal, common = _period_ari(period_features, "kmeans", seed, k)
                report = clustering_quality(x, labels, "kmeans", k=k,
                    seed_ari=float(min(seed_scores)), temporal_ari=temporal, temporal_n_common=common)
                comparison.append(report)
                if (report["min_group_size"] >= minimum and report["seed_ari"] >= 0.75
                        and report["n_segments_with_history"] == k and report["silhouette_score"] is not None):
                    kmeans_fits.append((report, model))
        if fixed_k is not None:
            selected = [fit for fit in kmeans_fits if fit[0]["k"] == fixed_k]
            if not selected:
                raise ValueError(f"Fixed k={fixed_k} did not pass minimum size and seed stability checks")
            chosen, fitted = selected[0]
        elif kmeans_fits:
            best_silhouette = max(report["silhouette_score"] for report, _ in kmeans_fits)
            competitive = [fit for fit in kmeans_fits
                           if fit[0]["silhouette_score"] >= best_silhouette - 0.02]
            chosen, fitted = max(competitive, key=lambda fit: (
                fit[0]["temporal_ari"] if fit[0]["temporal_ari"] is not None else -1,
                fit[0]["silhouette_score"], -fit[0]["k"],
            ))
        else:
            chosen = comparison[1]
        labels = fitted.labels_ if fitted is not None else baselines["rule_based"]
        segment_labels = pd.Series(labels, index=active["user_id"])
    elif fixed_k is not None:
        raise ValueError("No clients with transaction history to fit the fixed model")

    groups = active.assign(group=active["user_id"].map(segment_labels)).groupby("group", sort=True)
    ordered = groups["avg_monthly_spend_rub"].mean().sort_values(kind="stable").index
    ids, names = {}, {}
    for segment_id, group in enumerate(ordered, start=1):
        members = groups.get_group(group)
        spend = members["avg_monthly_spend_rub"].mean()
        check = members["avg_transaction_rub"].mean()
        key = str(group)
        ids[key] = segment_id
        names[key] = f"Группа {segment_id} · {spend / 1_000:.1f} тыс. ₽/мес, чек {check:.0f} ₽"

    model = BehavioralSegmentModel(
        MODEL_VERSION, chosen["method"] if chosen is not None else "cold_start_only",
        seed, FEATURE_START, FEATURE_CUTOFF, columns,
        scaler.mean_.tolist() if scaler is not None else [],
        scaler.scale_.tolist() if scaler is not None else [],
        fitted.cluster_centers_.tolist() if fitted is not None else [], ids, names,
    )
    segments = model.assign(user_features)
    # Detect any assignment drift before persisting the fitted model.
    if len(active):
        expected = segment_labels.map(lambda label: ids[str(label)]).sort_index()
        actual = segments.set_index("user_id").loc[expected.index, "segment_id"]
        if not np.array_equal(actual.to_numpy(), expected.to_numpy()):
            raise RuntimeError("Saved transform or nearest-center mapping differs from fit")
    metrics = {
        "selected_method": model.method,
        "selection_mode": "fixed" if fixed_k is not None else "search",
        "n_segments": int(segments["segment_id"].nunique()), "random_state": seed,
        "feature_period_start": FEATURE_START, "feature_period_end": "2024-12",
        **{metric: chosen.get(metric) if chosen is not None else None for metric in (
            "silhouette_score", "davies_bouldin_score", "calinski_harabasz_score",
            "k", "seed_ari", "temporal_ari", "temporal_n_common",
        )},
        "n_cold_start": int(segments["is_cold_start"].sum()), "alternatives": comparison,
        "selection_rule": (
            f"Selected fixed k={fixed_k} after the historical comparison."
            if fixed_k is not None else
            f"KMeans requires at least {minimum} active clients per group and seed ARI >= 0.75. "
            "Among runs within 0.02 of the best eligible silhouette, prioritize half-year ARI. "
            "Fall back to behavioral rules if no KMeans run qualifies."
        ),
        "limitations": [
            "Clustering and stability scores exclude cold-start clients.",
            "The banking segment is a diagnostic comparison only.",
            "Clustering scores and half-year stability do not estimate cashback policy value.",
        ],
    }
    return model, metrics


def fit_segments(
    user_features: pd.DataFrame,
    config: dict,
    *,
    period_features: tuple[pd.DataFrame, pd.DataFrame] | None = None,
) -> tuple[pd.DataFrame, dict]:
    """Return the existing segment mapping and metrics contract."""
    model, metrics = fit_behavioral_model(user_features, config, period_features=period_features)
    return model.assign(user_features), metrics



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
    parser.add_argument("--config", type=Path, default=Path("configs/config.yaml"))
    parser.add_argument("--data", type=Path)
    parser.add_argument("--processed", type=Path)
    parser.add_argument("--artifacts", type=Path)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--n-clusters", type=int, help="Override the approved behavioral cluster count")
    selection.add_argument("--search", action="store_true", help="Search cluster counts in a separate run")
    parser.add_argument("--assign-features", type=Path, help="Assign from already-built customer features")
    parser.add_argument("--model", type=Path, help="Path to the fitted behavioral model JSON")
    parser.add_argument("--output", type=Path, help="Output Parquet for assignment mode")
    args = parser.parse_args()

    config = load_config(args.config)
    paths = {name: Path(value) for name, value in config["paths"].items()}
    if args.assign_features:
        if args.output is None:
            parser.error("--assign-features requires --output")
        model_path = args.model or paths["models"] / MODEL_FILE
        model = BehavioralSegmentModel.load(model_path)
        assignments = model.assign(pd.read_parquet(args.assign_features))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        assignments.to_parquet(args.output, index=False)
        print(f"Assigned {len(assignments):,} clients using {model_path}")
        return

    data = args.data or paths["raw_data"]
    processed = args.processed or paths["processed_data"]
    artifacts = args.artifacts or (
        paths["artifacts"] / "runs" / "behavioral_search" if args.search else paths["artifacts"]
    )
    model_path = args.model or (
        artifacts / "models" / MODEL_FILE
        if args.artifacts is not None or args.search else paths["models"] / MODEL_FILE
    )
    options = config["segmentation"]
    options["n_clusters"] = (
        None if args.search else args.n_clusters if args.n_clusters is not None
        else options.get("n_clusters") or SELECTED_K
    )
    users, categories = read_dimensions(data)
    panel = pd.read_parquet(processed / "panel.parquet")
    features = build_features(panel, users, FEATURE_CUTOFF)
    halves = (
        build_features(panel, users, "2024-07"),
        build_features(panel, users, FEATURE_CUTOFF, start_month="2024-07"),
    )
    model, metrics = fit_behavioral_model(features, config, period_features=halves)
    segments = model.assign(features)
    profiles, category_profiles = build_profiles(panel, features, segments, categories)
    model.save(model_path)
    pd.testing.assert_frame_equal(BehavioralSegmentModel.load(model_path).assign(features), segments)
    metrics["verified_model_replay_rows"] = len(segments)
    artifacts.mkdir(parents=True, exist_ok=True)
    features.to_parquet(processed / "user_features.parquet", index=False)
    for name, frame in (("segments", segments), ("segment_profiles", profiles),
                        ("segment_category_profiles", category_profiles)):
        frame.to_parquet(artifacts / f"{name}.parquet", index=False)
    (artifacts / "segmentation_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8",
    )
    print(f"Segments: {metrics['n_segments']}; method: {metrics['selected_method']}; clients: {len(segments):,}")


if __name__ == "__main__":
    main()
