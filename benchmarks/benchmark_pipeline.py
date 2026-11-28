"""Profile the real production steps or a labeled synthetic preprocessing stress test."""

import argparse
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import pandas as pd
import psutil

from src.storage import write_json

STAGES = {
    "preprocessing": (
        ("-m", "src.preprocessing", "--data", "hackathon_cashback"),
        (
            "data/processed/transactions_clean.parquet",
            "data/processed/panel.parquet",
            "data/processed/organic_spend.parquet",
        ),
    ),
    "segmentation": (
        ("-m", "src.segmentation", "--data", "hackathon_cashback"),
        ("artifacts/segments.parquet", "data/processed/user_features.parquet"),
    ),
    "training": (
        ("-m", "scripts.run_training"),
        (
            "artifacts/user_predictions.parquet",
            "artifacts/monthly_predictions.parquet",
            "artifacts/predictions.parquet",
            "artifacts/backtest_results.parquet",
        ),
    ),
    "decision": (
        ("-m", "src.pipeline", "--handoff", "artifacts/ml_handoff.json"),
        (
            "artifacts/submission.csv",
            "artifacts/candidates.parquet",
            "artifacts/recommendations.parquet",
            "artifacts/selected_offers.parquet",
        ),
    ),
    "integrity": (("scripts/validate_artifacts.py", "artifacts/manifest.json"), ()),
    "validator": (
        (
            "hackathon_cashback/check_submission.py",
            "submission.csv",
            "--data",
            "hackathon_cashback",
        ),
        (),
    ),
}


def sample(process):
    rss = 0
    for member in [process, *process.children(recursive=True)]:
        try:
            memory = member.memory_info()
            rss += getattr(memory, "peak_wset", memory.rss)
        except psutil.NoSuchProcess:
            continue
    return rss


def profile(arguments, files):
    start = perf_counter()
    peak = 0
    with subprocess.Popen([sys.executable, *arguments]) as child:
        process = psutil.Process(child.pid)
        while child.poll() is None:
            try:
                peak = max(peak, sample(process))
            except psutil.NoSuchProcess:
                child.wait()
                break
            try:
                child.wait(timeout=0.05)
            except subprocess.TimeoutExpired:
                continue
        if child.returncode:
            raise subprocess.CalledProcessError(child.returncode, child.args)
    return {
        "seconds": round(perf_counter() - start, 3),
        "peak_process_tree_mib": round(peak / 1024**2, 2),
        "selected_outputs_bytes": {Path(file).name: Path(file).stat().st_size for file in files},
    }


def replicate(raw, data, copies):
    for file in ("categories.csv", "offer_rules.json"):
        shutil.copyfile(raw / file, data / file)
    for file in ("users.csv", "offers_log.csv", "transactions.csv"):
        # The case identifiers are positive and far below these disjoint namespace sizes.
        written = 0
        for copy in range(copies):
            for frame in pd.read_csv(raw / file, sep=";", chunksize=200_000):
                frame["user_id"] += 100_000 * copy
                if "tx_id" in frame:
                    frame["tx_id"] += 100_000_000 * copy
                frame.to_csv(data / file, sep=";", index=False, mode="a", header=written == 0)
                written += len(frame)


def stress_preprocessing(copies):
    with TemporaryDirectory() as temporary:
        directory = Path(temporary)
        data, out, artifacts = (
            directory / name for name in ("SYNTHETIC", "processed", "artifacts")
        )
        data.mkdir()
        replicate(Path("hackathon_cashback"), data, copies)
        arguments = (
            "-m",
            "src.preprocessing",
            "--data",
            data,
            "--out",
            out,
            "--artifacts",
            artifacts,
        )
        metrics = profile(arguments, (out / Path(file).name for file in STAGES["preprocessing"][1]))
        quality = json.loads((artifacts / "data_quality.json").read_text(encoding="utf-8"))
        return dict(
            metrics,
            is_synthetic=True,
            copies=copies,
            n_users=quality["n_users"],
            n_transactions=quality["n_transactions_raw"],
            n_panel_rows=quality["n_panel_rows"],
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--stage", action="append", choices=STAGES)
    group.add_argument("--synthetic-preprocessing-copies", type=int)
    parser.add_argument("--output", type=Path, default=Path("outputs/pipeline_profile.json"))
    args = parser.parse_args()
    report = {"platform": platform.platform(), "python": platform.python_version(), "stages": {}}
    if args.synthetic_preprocessing_copies is not None:
        if args.synthetic_preprocessing_copies < 2:
            parser.error("The synthetic run needs at least two copies")
        report["stages"]["preprocessing"] = stress_preprocessing(
            args.synthetic_preprocessing_copies
        )
    else:
        for name in args.stage or STAGES:
            report["stages"][name] = dict(profile(*STAGES[name]), is_synthetic=False)
            write_json(args.output, report)
    write_json(args.output, report)


if __name__ == "__main__":
    main()
