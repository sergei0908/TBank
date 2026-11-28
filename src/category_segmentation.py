"""Segment clients by their spending mix across cashback category groups."""

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, pairwise_distances_argmin
from threadpoolctl import threadpool_limits

from .features import build_features
from .preprocessing import read_dimensions
from .segmentation import FEATURE_CUTOFF, RANDOM_STATE, build_profiles, clustering_quality

CATEGORY_GROUPS = {
    "Повседневные покупки": ("supermarkets", "convenience", "department"),
    "Авто и платные дороги": ("fuel", "tolls", "auto"),
    "Такси и общественный транспорт": ("taxi", "transit"),
    "Кафе и рестораны": ("restaurants", "fastfood"),
    "Дом, связь и техника": ("utilities", "telecom", "digital", "home", "electronics"),
    "Здоровье и уход": ("pharmacy", "beauty", "health"),
    "Одежда и досуг": ("clothing", "entertainment", "hobby"),
    "Путешествия": ("travel",),
}
COLD_START_NAME = "Без покупок в доступных категориях"
MIN_GROUP_SIZE = 50
MODEL_VERSION = 1


def make_category_groups(categories: pd.DataFrame) -> dict[str, list[int]]:
    """Resolve group membership via the eligible slugs from the current catalog."""
    eligible = categories.loc[categories["eligible"]]
    ids_by_slug = eligible.set_index("slug")["category_id"]
    configured = [slug for members in CATEGORY_GROUPS.values() for slug in members]
    if (
        not ids_by_slug.index.is_unique
        or len(configured) != len(set(configured))
        or set(ids_by_slug.index) != set(configured)
    ):
        raise ValueError("Each eligible category slug must belong to exactly one configured group")
    return {
        name: [int(ids_by_slug[slug]) for slug in slugs] for name, slugs in CATEGORY_GROUPS.items()
    }


def _group_shares(features: pd.DataFrame, groups: dict[str, list[int]]) -> pd.DataFrame:
    columns = {
        name: [f"category_{category}_share" for category in members]
        for name, members in groups.items()
    }
    values = features[[column for members in columns.values() for column in members]].to_numpy(
        dtype=float
    )
    if not np.isfinite(values).all() or (values < 0).any():
        raise ValueError("Category shares must be finite and nonnegative")
    shares = pd.DataFrame(
        {name: features[members].sum(axis=1) for name, members in columns.items()},
        index=features.index,
    )
    return shares.div(shares.sum(axis=1).replace(0, np.nan), axis=0).fillna(0)


@dataclass(frozen=True)
class CategorySegmentModel:
    """Portable fitted state for exact nearest-centroid assignment without refitting."""

    version: int
    category_groups: dict[str, list[int]]
    centers: list[list[float]]
    segment_ids: list[int]
    segment_names: list[str]
    feature_cutoff: str
    random_state: int

    def assign(self, features: pd.DataFrame) -> pd.DataFrame:
        if features["user_id"].isna().any() or features["user_id"].duplicated().any():
            raise ValueError("Expected one non-null user_id per feature row")
        shares = _group_shares(features, self.category_groups)
        has_spend = shares.sum(axis=1).gt(0).to_numpy()
        ids = np.zeros(len(features), dtype=np.int32)
        names = np.full(len(features), COLD_START_NAME, dtype=object)
        if has_spend.any():
            x = np.sqrt(shares.loc[has_spend].to_numpy())
            centers = np.asarray(self.centers, dtype=float)
            closest = pairwise_distances_argmin(x, centers)
            ids[has_spend] = np.asarray(self.segment_ids, dtype=np.int32)[closest]
            names[has_spend] = np.asarray(self.segment_names, dtype=object)[closest]
        return pd.DataFrame(
            {
                "user_id": features["user_id"].to_numpy(dtype=np.int32),
                "segment_id": ids,
                "segment_name": pd.array(names, dtype="string"),
                "bank_segment": pd.array(features["bank_segment"], dtype="string"),
                "is_cold_start": ~has_spend,
            }
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(path, asdict(self))

    @classmethod
    def load(cls, path: Path) -> "CategorySegmentModel":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["version"] != MODEL_VERSION:
            raise ValueError("Unsupported category segment model version")
        return cls(**payload)


def _fit(x: np.ndarray, k: int, seed: int) -> KMeans:
    return KMeans(n_clusters=k, random_state=seed, n_init=10).fit(x)


def _half_year_score(
    half_shares: tuple[pd.DataFrame, pd.DataFrame] | None,
    k: int,
    seed: int,
) -> tuple[float | None, int]:
    if half_shares is None:
        return None, 0
    left, right = (period.loc[period.sum(axis=1).gt(0)] for period in half_shares)
    common = left.index.intersection(right.index)
    if min(len(left), len(right)) <= k or len(common) < 2:
        return None, len(common)
    left_labels = pd.Series(_fit(np.sqrt(left.to_numpy()), k, seed).labels_, index=left.index)
    right_labels = pd.Series(_fit(np.sqrt(right.to_numpy()), k, seed).labels_, index=right.index)
    return float(adjusted_rand_score(left_labels.loc[common], right_labels.loc[common])), len(
        common
    )


def fit_category_segments(
    features: pd.DataFrame,
    categories: pd.DataFrame,
    *,
    half_year_features: tuple[pd.DataFrame, pd.DataFrame] | None = None,
    candidate_clusters: tuple[int, ...] = (3, 4, 5, 6, 7, 8),
    min_group_size: int = MIN_GROUP_SIZE,
    seed: int = RANDOM_STATE,
) -> tuple[CategorySegmentModel, dict]:
    """Fit on category spend shares and retain stable clusters with usable sample sizes."""
    groups = make_category_groups(categories)
    shares = _group_shares(features.set_index("user_id", verify_integrity=True), groups)
    shares = shares.loc[shares.sum(axis=1).gt(0)].sort_index()
    half_shares = (
        tuple(
            _group_shares(frame.set_index("user_id", verify_integrity=True), groups)
            for frame in half_year_features
        )
        if half_year_features is not None
        else None
    )
    x = np.sqrt(shares.to_numpy())
    alternatives = []
    accepted = []
    with threadpool_limits(limits=1):
        for k in sorted(set(candidate_clusters)):
            if not 1 < k < len(x):
                continue
            model = _fit(x, k, seed)
            seed_ari = min(
                adjusted_rand_score(model.labels_, _fit(x, k, alt).labels_)
                for alt in (seed + 1, seed + 2)
            )
            temporal_ari, common = _half_year_score(half_shares, k, seed)
            metric = clustering_quality(
                x,
                model.labels_,
                "category_groups",
                k=k,
                seed_ari=float(seed_ari),
                temporal_ari=temporal_ari,
                temporal_n_common=common,
            )
            alternatives.append(metric)
            if (
                metric["n_segments_with_history"] == k
                and metric["min_group_size"] >= min_group_size
                and seed_ari >= 0.75
                and metric["silhouette_score"] is not None
            ):
                accepted.append((metric, model))
    if not accepted:
        raise ValueError(
            "No category clusters meet the minimum size and seed stability constraints"
        )

    best_silhouette = max(metric["silhouette_score"] for metric, _ in accepted)
    selected, fitted = max(
        (fit for fit in accepted if fit[0]["silhouette_score"] >= best_silhouette - 0.02),
        key=lambda fit: (
            fit[0]["temporal_ari"] if fit[0]["temporal_ari"] is not None else -1,
            fit[0]["silhouette_score"],
            -fit[0]["k"],
        ),
    )
    # Label clusters by which spend groups over-index against the active population.
    average = shares.mean()
    cluster_average = shares.groupby(fitted.labels_).mean()
    named = []
    for cluster, lift in (cluster_average - average).iterrows():
        ranked = lift.sort_values(ascending=False, kind="stable")
        primary, secondary = ranked.index[:2]
        named.append(
            (list(groups).index(primary), -ranked.iloc[0], int(cluster), primary, secondary)
        )
    segment_ids = [0] * fitted.n_clusters
    segment_names = [""] * fitted.n_clusters
    used_names = set()
    for segment_id, (_, _, cluster, primary, secondary) in enumerate(sorted(named), start=1):
        name = primary if primary not in used_names else f"{primary} · {secondary.lower()}"
        if name in used_names:
            name = f"{name} · группа {segment_id}"
        used_names.add(name)
        segment_ids[cluster] = segment_id
        segment_names[cluster] = name
    model = CategorySegmentModel(
        MODEL_VERSION,
        groups,
        fitted.cluster_centers_.tolist(),
        segment_ids,
        segment_names,
        FEATURE_CUTOFF,
        seed,
    )
    assigned = model.assign(features)
    metrics = {
        "selected_method": "category_groups",
        "n_segments": int(assigned["segment_id"].nunique()),
        "random_state": seed,
        "feature_period_start": "2024-01",
        "feature_period_end": "2024-12",
        **{
            key: selected[key]
            for key in (
                "k",
                "silhouette_score",
                "davies_bouldin_score",
                "calinski_harabasz_score",
                "seed_ari",
                "temporal_ari",
                "temporal_n_common",
            )
        },
        "n_cold_start": int(assigned["is_cold_start"].sum()),
        "min_group_size": min_group_size,
        "alternatives": alternatives,
        "economic_backtest": "pending_shared_ml2_evaluation",
    }
    return model, metrics


def group_profiles(
    category_profiles: pd.DataFrame,
    groups: dict[str, list[int]],
) -> pd.DataFrame:
    """Return actual 2024 ruble shares per group, relative to eligible spend."""
    membership = {category: name for name, categories in groups.items() for category in categories}
    source = category_profiles.assign(
        category_group=category_profiles["category_id"].map(membership)
    )
    profile = source.groupby(["segment_id", "category_group"], as_index=False).agg(
        spend_2024_rub=("total_spend_2024_rub", "sum"),
    )
    totals = profile.groupby("segment_id")["spend_2024_rub"].transform("sum")
    profile["eligible_spend_share"] = (
        profile["spend_2024_rub"].div(totals.replace(0, np.nan)).fillna(0)
    )
    population = profile.groupby("category_group")["spend_2024_rub"].sum()
    profile["population_spend_share"] = profile["category_group"].map(population / population.sum())
    profile["share_difference"] = (
        profile["eligible_spend_share"] - profile["population_spend_share"]
    )
    profile.loc[totals.eq(0), "share_difference"] = np.nan
    return profile.astype({"category_group": "string", "segment_id": "int32"})


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fit = commands.add_parser("fit")
    fit.add_argument("--data", type=Path, default=Path("hackathon_cashback"))
    fit.add_argument("--processed", type=Path, default=Path("data/processed"))
    fit.add_argument("--artifacts", type=Path, default=Path("artifacts/category_groups"))
    assign = commands.add_parser("assign")
    assign.add_argument("--features", type=Path, required=True)
    assign.add_argument("--model", type=Path, required=True)
    assign.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "assign":
        model = CategorySegmentModel.load(args.model)
        assigned = model.assign(pd.read_parquet(args.features))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        assigned.to_parquet(args.output, index=False)
        return

    users, categories = read_dimensions(args.data)
    panel = pd.read_parquet(args.processed / "panel.parquet")
    features = build_features(panel, users, FEATURE_CUTOFF)
    halves = (
        build_features(panel, users, "2024-07"),
        build_features(panel, users, FEATURE_CUTOFF, start_month="2024-07"),
    )
    model, metrics = fit_category_segments(features, categories, half_year_features=halves)
    segments = model.assign(features)
    profiles, category_profiles = build_profiles(panel, features, segments, categories)
    grouped = group_profiles(category_profiles, model.category_groups)
    for segment_id, rows in grouped.loc[grouped["share_difference"].gt(0)].groupby("segment_id"):
        top = rows.nlargest(3, "share_difference")
        text = ", ".join(
            f"{r.category_group} ({r.eligible_spend_share:.1%})" for r in top.itertuples()
        )
        profiles.loc[profiles["segment_id"].eq(segment_id), "segment_description"] = (
            f"Группы категорий, доля которых выше относительно общей структуры трат: {text}"
        )
    profiles.loc[profiles["segment_id"].eq(0), "segment_description"] = (
        "У клиентов группы нет успешных покупок в доступных для кешбэка категориях за 2024 год."
    )
    args.artifacts.mkdir(parents=True, exist_ok=True)
    for name, frame in (
        ("segments", segments),
        ("segment_profiles", profiles),
        ("segment_category_profiles", category_profiles),
        ("segment_category_group_profiles", grouped),
    ):
        frame.to_parquet(args.artifacts / f"{name}.parquet", index=False)
    model.save(args.artifacts / "models" / "category_segments.json")
    _write_json(args.artifacts / "segmentation_metrics.json", metrics)
    print(f"Category segments: {metrics['n_segments']}; clients: {len(segments):,}")


if __name__ == "__main__":
    main()
