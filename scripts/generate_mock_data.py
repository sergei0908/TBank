"""Build a synthetic segment-quarter example for backend and dashboard development."""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from time import monotonic

import pandas as pd
import pyarrow

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "hackathon_cashback"
MONTHS = ("2025-10", "2025-11", "2025-12")
CUTOFF = "2025-09-30"
MODEL = "demo_response"
SEGMENTATION = "demo_segments"
SPEND = ((100, 0), (20000, 500), (200, 100))


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tables(rules):
    categories = pd.read_csv(RAW / "categories.csv", sep=";", dtype={"category_id": str})
    categories = categories.loc[categories.category_id.isin(["1", "5"])].rename(columns={"name": "category_name"})
    segments, ledger, predictions, candidates = [], [], [], []
    for index, amounts in enumerate(SPEND):
        group = f"g{index}"
        users = [f"{2 * index + offset:04}" for offset in (1, 2)]
        segments.extend(dict(user_id=user, segment_id=group, segmentation_id=SEGMENTATION,
                             as_of=CUTOFF) for user in users)
        for category, amount in zip(categories.itertuples(), amounts, strict=True):
            key = dict(category_id=category.category_id)
            ledger.extend(dict(**key, user_id=user, positive_2024_rub=12 * amount,
                               base_month_rub=amount, eligible=True) for user in users)
            for rate in rules["rate_grid_pct"]:
                if not category.eligible or rate > category.r_max_pct:
                    continue
                base = float(max(amount, 50))
                uplift = base * rate * 2 if index != 2 else 0.0
                payout = (base + uplift) * rate / 100
                for user in users:
                    for month in MONTHS:
                        predictions.append(dict(**key, user_id=user, month=month, rate_pct=rate,
                            mu0_rub=base, mur_rub=base + uplift, uplift_rub=uplift,
                            expected_cashback_rub=payout, support_n_treated=12, support_n_control=24,
                            fallback_level="demo", model_id=MODEL, as_of=CUTOFF))
                observations = len(users) * len(MONTHS)
                margin = observations * uplift * category.m_c
                cashback = observations * payout
                candidates.append(dict(**key, segment_id=group, rate_pct=rate, n_users=len(users),
                    base_month_rub=amount * len(users), budget_cost_rub=amount * observations * rate / 100,
                    uplift_rub=uplift * observations, margin_hat_rub=margin, expected_cashback_rub=cashback,
                    profit_hat_rub=margin - cashback, decision_value_rub=margin - cashback))
    return {"categories": categories, "segments": pd.DataFrame(segments), "budget_ledger": pd.DataFrame(ledger),
            "predictions": pd.DataFrame(predictions), "candidates": pd.DataFrame(candidates)}


def generate(parent: Path) -> Path:
    """Publish a complete fixture atomically and return its versioned directory."""
    start = monotonic()
    parent.mkdir(parents=True, exist_ok=True)
    commit = os.environ.get("TBANK_REVISION") or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    with tempfile.TemporaryDirectory(dir=parent) as temporary:
        stage = Path(temporary) / "snapshot"
        stage.mkdir()
        rules_path = RAW / "offer_rules.json"
        rules = json.loads(rules_path.read_text())
        for name, table in _tables(rules).items():
            table.to_parquet(stage / f"{name}.parquet", index=False)
        (stage / "offer_rules.json").write_bytes(rules_path.read_bytes())
        invalid = stage / "invalid"
        invalid.mkdir()
        (invalid / "rate_above_cap.csv").write_text("user_id;category_id;rate_pct\n0001;1;7\n0002;1;7\n")
        hashes = {str(path.relative_to(stage)): _hash(path) for path in sorted(stage.rglob("*")) if path.is_file()}
        metadata = dict(is_fixture=True, model_id=MODEL, segmentation_id=SEGMENTATION, seed=42,
                        cutoff=CUTOFF, git_commit=commit, config_hash=_hash(rules_path),
                        raw_hash=_hash(RAW / "categories.csv"), artifact_hashes=hashes,
                        versions={"pandas": pd.__version__, "pyarrow": pyarrow.__version__})
        fingerprint = hashlib.sha256(json.dumps(metadata, sort_keys=True).encode()).hexdigest()[:16]
        run_id = f"fixture-{fingerprint}"
        dest = parent / run_id
        (stage / "manifest.json").write_text(json.dumps(dict(metadata, run_id=run_id,
            runtime_seconds=monotonic() - start), indent=2) + "\n")
        try:
            stage.rename(dest)
        except OSError:
            if not dest.is_dir() or any(_hash(dest / name) != digest for name, digest in hashes.items()):
                raise
            stored = json.loads((dest / "manifest.json").read_text())
            if stored.get("run_id") != run_id or any(stored.get(k) != v for k, v in metadata.items()):
                raise ValueError(f"Inconsistent fixture manifest: {dest}")
        return dest


if __name__ == "__main__":
    print(f"DEMO DATA — демонстрационные данные: {generate(ROOT / 'artifacts/runs')}")
