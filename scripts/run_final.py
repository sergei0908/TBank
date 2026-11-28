"""Build the quarterly submission from official raw data in a project checkout."""

import subprocess
import sys
from pathlib import Path


def main() -> None:
    """Run each team's production entry point and verify the published CSV."""
    root = Path(__file__).resolve().parents[1]
    for args in (
        ["-m", "src.preprocessing", "--data", "hackathon_cashback"],
        ["-m", "src.segmentation", "--data", "hackathon_cashback"],
        ["-m", "scripts.run_training"],
        ["-m", "src.pipeline", "--handoff", "artifacts/ml_handoff.json"],
        ["scripts/validate_artifacts.py", "artifacts/manifest.json"],
        [
            "hackathon_cashback/check_submission.py",
            "submission.csv",
            "--data",
            "hackathon_cashback",
        ],
    ):
        subprocess.run([sys.executable, *args], cwd=root, check=True)


if __name__ == "__main__":
    main()
