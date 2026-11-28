"""Stage and publish validated decision artifacts with a checksum manifest."""

import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path
from tempfile import NamedTemporaryFile


def digest(path: Path) -> str:
    """Calculate a SHA-256 without loading the entire file into RAM."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path: Path, value: dict) -> None:
    """Serialize standards-compliant UTF-8 JSON."""
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )


def publish(
    stage: Path,
    destination: Path,
    manifest: dict,
    counts: dict[str, int],
    submission_path: Path | None,
) -> Path:
    """Publish complete files under a writer lock; the manifest is the last commit marker.

    Readers working during a new publication should verify hashes against their manifest.
    """
    manifest["files"] = {
        name: {"rows": count, "sha256": digest(stage / name)} for name, count in counts.items()
    }
    write_json(stage / "manifest.json", manifest)
    lock = sqlite3.connect(destination / ".publish.lock", timeout=30)
    try:
        lock.execute("BEGIN EXCLUSIVE")
        runs = destination / "runs"
        runs.mkdir(exist_ok=True)
        snapshot = runs / manifest["run_id"]
        if snapshot.exists():
            previous = json.loads((snapshot / "manifest.json").read_text())
            if previous["files"] != manifest["files"] or any(
                digest(snapshot / name) != item["sha256"]
                for name, item in previous["files"].items()
            ):
                raise ValueError(f"Conflicting or damaged snapshot: {snapshot}")
        else:
            stage.rename(snapshot)

        # Never replace ML-produced inputs at their contract locations.
        inputs = {"segments.parquet", "monthly_predictions.parquet", "predictions.parquet"}
        targets = {destination / name: snapshot / name for name in counts if name not in inputs}
        if submission_path is not None:
            targets[submission_path] = snapshot / "submission.csv"
        # The immutable manifest includes dashboard inputs. The flat manifest indexes
        # published outputs only and points readers to the complete snapshot.
        flat = dict(
            manifest,
            files={k: v for k, v in manifest["files"].items() if k not in inputs},
            snapshot_path=str(snapshot.relative_to(destination)),
        )
        flat_source = stage.parent / "flat-manifest.json"
        write_json(flat_source, flat)
        targets[destination / "manifest.json"] = flat_source
        for target, source in targets.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                temp = Path(tmp.name)
            try:
                shutil.copyfile(source, temp)
                os.replace(temp, target)
            finally:
                temp.unlink(missing_ok=True)
    finally:
        lock.close()
    return snapshot / "manifest.json"
