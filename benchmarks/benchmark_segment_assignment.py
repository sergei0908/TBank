"""Benchmark assignment with a fixed ML1 model and a 100K-row synthetic replay."""

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from src.segmentation import BehavioralSegmentModel


def measure(features_path, model_path, clients, repeats):
    if min(clients, repeats) < 1:
        raise ValueError("Client and repeat counts must be positive")
    source = pd.read_parquet(features_path)
    # Repeat the real feature distribution under fresh, unique IDs.
    block = source.iloc[np.arange(clients) % len(source)].reset_index(drop=True)
    block["user_id"] = np.arange(clients, dtype=np.int32)
    model = BehavioralSegmentModel.load(model_path)
    core_times, cli_times = [], []
    with threadpool_limits(limits=1):
        model.assign(block)
        for _ in range(repeats):
            start = perf_counter()
            expected = model.assign(block)
            core_times.append(perf_counter() - start)
    with TemporaryDirectory() as tmp:
        inputs, output = Path(tmp) / "features.parquet", Path(tmp) / "segments.parquet"
        block.to_parquet(inputs, index=False)
        for _ in range(repeats):
            start = perf_counter()
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "src.segmentation",
                    "--assign-features",
                    str(inputs),
                    "--model",
                    str(model_path.resolve()),
                    "--output",
                    str(output),
                ],
                check=True,
                capture_output=True,
            )
            cli_times.append(perf_counter() - start)
        pd.testing.assert_frame_equal(expected, pd.read_parquet(output))
    return {
        "n_clients": clients,
        "n_repeats": repeats,
        "input": "synthetic replay of feature rows with unique customer IDs",
        "core_seconds": core_times,
        "core_median_seconds": float(np.median(core_times)),
        "cli_seconds": cli_times,
        "cli_median_seconds": float(np.median(cli_times)),
        "cli_includes": ["python startup", "model load", "parquet input and output", "assignment"],
        "core_compute_threads": 1,
        "platform": platform.platform(),
        "processor": platform.processor(),
        "python": platform.python_version(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--features", type=Path, default=Path("data/processed/user_features.parquet")
    )
    parser.add_argument(
        "--model", type=Path, default=Path("artifacts/models/behavioral_segments.json")
    )
    parser.add_argument("--clients", type=int, default=100_000)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument(
        "--out", type=Path, default=Path("artifacts/segmentation_assignment_benchmark.json")
    )
    args = parser.parse_args()
    if args.out.resolve() in {args.features.resolve(), args.model.resolve()}:
        parser.error("Output must not overwrite model inputs")
    report = measure(args.features, args.model, args.clients, args.repeats)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )
    print(report)


if __name__ == "__main__":
    main()
