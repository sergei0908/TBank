"""Measure bootstrap stability without replacing the frozen ML1 mapping."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import adjusted_rand_score, pairwise_distances_argmin, silhouette_score
from threadpoolctl import threadpool_limits

from src.segmentation import (
    BehavioralSegmentModel,
    _fit_kmeans,
    _fit_projection,
    _projection,
)

K_VALUES = (2, 3, 4, 5)
BOOTSTRAP_SEED = 42


def _quantiles(values):
    p05, median, p95 = np.quantile(values, [0.05, 0.5, 0.95])
    return {"p05": float(p05), "median": float(median), "p95": float(p95)}


def measure_stability(segments_path, features_path, model_path, repeats):
    if repeats < 1:
        raise ValueError("At least one bootstrap repeat is required")
    roster = pd.read_parquet(segments_path).sort_values("user_id").reset_index(drop=True)
    features = pd.read_parquet(features_path).sort_values("user_id").reset_index(drop=True)
    model = BehavioralSegmentModel.load(model_path)
    pd.testing.assert_frame_equal(model.assign(features), roster)

    active = features.loc[features["has_transaction_history"]]
    reference = roster.loc[~roster["is_cold_start"], "segment_id"].to_numpy()
    space = _projection(
        active, model.category_columns, np.asarray(model.mean), np.asarray(model.scale)
    )
    random = np.random.default_rng(BOOTSTRAP_SEED)
    records = {k: [] for k in K_VALUES}
    with threadpool_limits(limits=1):
        for _ in range(repeats):
            indices = random.integers(len(active), size=len(active))
            sample = active.iloc[indices]
            boot_space, columns, scaler = _fit_projection(sample)
            full_space = _projection(active, columns, scaler.mean_, scaler.scale_)
            out_of_bag = np.bincount(indices, minlength=len(active)) == 0
            for k in K_VALUES:
                fitted = _fit_kmeans(boot_space, k, model.random_state)
                predicted = pairwise_distances_argmin(full_space, fitted.cluster_centers_)
                sizes = np.bincount(predicted, minlength=k)
                records[k].append(
                    {
                        "ari": float(adjusted_rand_score(reference, predicted)),
                        "ari_out_of_bag": float(
                            adjusted_rand_score(reference[out_of_bag], predicted[out_of_bag])
                        ),
                        "silhouette": float(silhouette_score(space, predicted)),
                        "group_sizes": sorted(sizes.tolist()),
                    }
                )

    results = {}
    for k, runs in records.items():
        size_by_rank = np.asarray([run["group_sizes"] for run in runs]).T
        results[str(k)] = {
            **{
                metric: _quantiles([run[metric] for run in runs])
                for metric in ("ari", "ari_out_of_bag", "silhouette")
            },
            "group_sizes_sorted": [_quantiles(sizes) for sizes in size_by_rank],
            "repeats": runs,
        }
    return {
        "segments_sha256": hashlib.sha256(segments_path.read_bytes()).hexdigest(),
        "n_bootstrap_repeats": repeats,
        "n_active_clients": len(active),
        "n_cold_start": int(roster["is_cold_start"].sum()),
        "reference_group_sizes": {
            str(key): int(count) for key, count in roster.groupby("segment_id").size().items()
        },
        "bootstrap_seed": BOOTSTRAP_SEED,
        "kmeans_seed": model.random_state,
        "reference_silhouette": float(silhouette_score(space, reference)),
        "comparison": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--segments", type=Path, default=Path("artifacts/segments.parquet"))
    parser.add_argument(
        "--features", type=Path, default=Path("data/processed/user_features.parquet")
    )
    parser.add_argument(
        "--model", type=Path, default=Path("artifacts/models/behavioral_segments.json")
    )
    parser.add_argument("--out", type=Path, default=Path("artifacts/segmentation_stability.json"))
    parser.add_argument("--repeats", type=int, default=50)
    args = parser.parse_args()
    if args.out.resolve() in {p.resolve() for p in (args.segments, args.features, args.model)}:
        parser.error("Output must not overwrite model inputs")
    report = measure_stability(args.segments, args.features, args.model, args.repeats)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )
    for k, result in report["comparison"].items():
        print(
            k,
            result["ari"],
            result["ari_out_of_bag"],
            result["silhouette"],
            [x["median"] for x in result["group_sizes_sorted"]],
        )


if __name__ == "__main__":
    main()
