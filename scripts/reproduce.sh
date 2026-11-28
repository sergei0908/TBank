#!/bin/sh
# Reproduce the backend fixture and contract tests from the repository root.
set -eu
cd "$(dirname "$0")/.."
python_bin=${PYTHON:-python}
"$python_bin" scripts/generate_mock_data.py
"$python_bin" scripts/validate_artifacts.py artifacts/mock/manifest.json
"$python_bin" -m unittest discover -s tests
