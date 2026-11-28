"""Train and evaluate a small offer-response baseline on a chronological holdout."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from catboost import CatBoostClassifier
from sklearn.metrics import average_precision_score, log_loss, roc_auc_score

SEED = 42
TARGET = "accepted"
TIME = "shown_at"
IDS = ["client_id", "offer_id"]
CATEGORICAL = ["offer_type", "channel"]
FEATURES = [*CATEGORICAL, "monthly_spend", "reward_pct"]


def make_demo_data() -> pd.DataFrame:
    """Generate the seeded offer-response training sample."""
    rng = np.random.default_rng(SEED)
    n_rows = 4000
    client_id = rng.integers(1, 1501, n_rows)
    offer_type = rng.choice(["cashback", "subscription", "savings"], n_rows)
    channel = rng.choice(["app", "email"], n_rows)
    monthly_spend = rng.lognormal(mean=10.1, sigma=0.65, size=n_rows).round(2)
    reward_pct = rng.choice([1, 3, 5, 7], n_rows)

    logits = (
        -2.4
        + 0.27 * reward_pct
        + 0.75 * (channel == "app")
        + 0.45 * (offer_type == "cashback")
        + 0.6 * (monthly_spend >= 35_000)
    )
    acceptance_probability = 1 / (1 + np.exp(-logits))
    return pd.DataFrame(
        {
            "client_id": client_id,
            "offer_id": np.arange(1, n_rows + 1),
            TIME: pd.date_range("2026-01-01", periods=n_rows, freq="h", tz="UTC"),
            "offer_type": offer_type,
            "channel": channel,
            "monthly_spend": monthly_spend,
            "reward_pct": reward_pct,
            TARGET: rng.binomial(1, acceptance_probability),
        }
    )


def load_data(path: Path | None) -> pd.DataFrame:
    """Load practice data, or generate the demo when no input is supplied."""
    if path is None:
        return make_demo_data()
    if path.suffix.lower() == ".csv":
        return pd.read_csv(path, dtype={column: "string" for column in IDS})
    if path.suffix.lower() == ".parquet":
        return pd.read_parquet(path)
    raise ValueError("Input must be a CSV or Parquet file.")


def split_data(data: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.Timestamp]:
    """Validate records and split chronologically without splitting tied timestamps."""
    required = {*IDS, TIME, TARGET, *FEATURES}
    missing = required.difference(data.columns)
    if missing:
        raise ValueError(f"Missing columns: {', '.join(sorted(missing))}")
    if data[IDS].isna().any().any() or data.duplicated(IDS).any():
        raise ValueError("Each (client_id, offer_id) pair must be present and unique.")
    if not data[TARGET].isin([0, 1]).all():
        raise ValueError(f"{TARGET} must contain only 0 and 1.")

    data[TIME] = pd.to_datetime(data[TIME], utc=True, errors="raise")
    if data[TIME].isna().any() or len(data) < 5:
        raise ValueError("Provide at least five rows with valid timestamps.")
    for column in CATEGORICAL:
        data[column] = data[column].astype("string").fillna("__missing__").astype(str)
    for column in set(FEATURES) - set(CATEGORICAL):
        data[column] = pd.to_numeric(data[column], errors="raise")

    data = data.sort_values(TIME, kind="stable")
    cutoff = data[TIME].iloc[int(len(data) * 0.8)]
    train = data.loc[data[TIME] < cutoff]
    validation = data.loc[data[TIME] >= cutoff]
    if train[TARGET].nunique() != 2 or validation[TARGET].nunique() != 2:
        raise ValueError("Both time splits must contain accepted and declined offers.")
    return train, validation, cutoff


def scores(actual: pd.Series, probabilities: pd.Series | np.ndarray) -> dict[str, float]:
    """Evaluate probabilistic predictions on the chronological holdout."""
    return {
        "roc_auc": roc_auc_score(actual, probabilities),
        "average_precision": average_precision_score(actual, probabilities),
        "log_loss": log_loss(actual, probabilities),
    }


def main() -> None:
    """Train the practice models and export their validation results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Labeled CSV or Parquet, or omit for demo data")
    parser.add_argument("--output-dir", type=Path, default=Path("outputs"))
    args = parser.parse_args()

    train, validation, cutoff = split_data(load_data(args.input))

    rates = train.groupby("offer_type")[TARGET].mean()
    baseline = validation["offer_type"].map(rates).fillna(train[TARGET].mean())
    model = CatBoostClassifier(
        iterations=150,
        depth=4,
        learning_rate=0.08,
        random_seed=SEED,
        thread_count=2,
        verbose=False,
        allow_writing_files=False,
    )
    model.fit(train[FEATURES], train[TARGET], cat_features=CATEGORICAL)
    probabilities = model.predict_proba(validation[FEATURES])[:, 1]

    result = {
        "data": "synthetic" if args.input is None else str(args.input),
        "validation_starts_at": cutoff.isoformat(),
        "train_rows": len(train),
        "validation_rows": len(validation),
        "offer_rate_baseline": scores(validation[TARGET], baseline),
        "catboost": scores(validation[TARGET], probabilities),
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    submission = validation[IDS].assign(acceptance_probability=probabilities)
    submission.to_csv(args.output_dir / "submission.csv", index=False)
    report = json.dumps(result, indent=2)
    (args.output_dir / "metrics.json").write_text(report + "\n", encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
